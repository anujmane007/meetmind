import hashlib
import struct
import uuid

import pytest

from app.models import Meeting, MeetingStatus
from app.pipeline.graph import run_pipeline
from app.routers import meetings
from app.services.gemini_client import GeminiError
from app.services.webm import webm_duration
from tests.conftest import make_wav


async def test_upload_returns_202_and_enqueues(client, upload, auth, queue, sessions, upload_dir):
    audio = make_wav(seconds=2)
    response = await upload(audio, notify_emails="a@example.com, B@example.com,a@example.com")
    assert response.status_code == 202
    assert response.json()["status"] == "uploaded"
    assert [str(i) for i in queue] == [response.json()["id"]]

    async with sessions() as session:
        meeting = await session.get(Meeting, uuid.UUID(response.json()["id"]))
    assert meeting.audio_sha256 == hashlib.sha256(audio).hexdigest()
    assert meeting.duration_seconds == 2
    assert meeting.notify_emails == ["a@example.com", "b@example.com"]
    assert [p.read_bytes() for p in upload_dir.iterdir()] == [audio]


@pytest.mark.parametrize(
    ("content", "filename", "status", "code"),
    [
        (b"hello", "notes.txt", 415, "unsupported_file_type"),
        (b"not audio", "fake.mp3", 422, "invalid_audio"),
        (b"not audio", "fake.webm", 422, "invalid_audio"),
        (b"", "empty.wav", 422, "invalid_audio"),
        (b"\0" * (1024 * 1024 + 1), "big.wav", 413, "file_too_large"),
        (b"\0" * (3 * 1024 * 1024), "huge.wav", 413, "file_too_large"),
        (make_wav(seconds=91 * 60, rate=10), "long.wav", 422, "audio_too_long"),
    ],
)
async def test_invalid_uploads_leave_nothing_behind(
    client, upload, auth, queue, upload_dir, content, filename, status, code
):
    response = await upload(content, filename)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert queue == []
    assert not upload_dir.exists() or not list(upload_dir.iterdir())
    assert (await client.get("/meetings", headers=auth)).json()["total"] == 0


@pytest.mark.parametrize("data", [{"title": "  "}, {"notify_emails": "a@example.com, nope"}])
async def test_invalid_form_fields(upload, data):
    response = await upload(**data)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_rate_limit_is_per_user(upload, login):
    for _ in range(3):
        assert (await upload()).status_code == 202
    response = await upload()
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 0 < int(response.headers["retry-after"]) <= 60
    assert (await upload(headers=await login("ben@example.com"))).status_code == 202


async def test_list_is_paginated_and_filtered(client, upload, auth, deps):
    ids = [(await upload(make_wav(n + 1), title=f"M{n}")).json()["id"] for n in range(3)]
    await run_pipeline(uuid.UUID(ids[0]), deps)

    page = (await client.get("/meetings?page=2&size=2", headers=auth)).json()
    assert (page["total"], [m["title"] for m in page["items"]]) == (3, ["M0"])
    done = (await client.get("/meetings?status=completed", headers=auth)).json()
    assert [m["id"] for m in done["items"]] == [ids[0]]


async def test_users_cannot_access_each_others_data(client, upload, auth, login, deps):
    meeting_id = (await upload()).json()["id"]
    await run_pipeline(uuid.UUID(meeting_id), deps)
    item_id = (await client.get("/action-items", headers=auth)).json()[0]["id"]

    other = await login("ben@example.com")
    for method, path in [
        ("GET", f"/meetings/{meeting_id}"),
        ("GET", f"/meetings/{meeting_id}/status"),
        ("POST", f"/meetings/{meeting_id}/retry"),
        ("DELETE", f"/meetings/{meeting_id}"),
        ("PATCH", f"/action-items/{item_id}"),
    ]:
        body = {"json": {"status": "done"}} if method == "PATCH" else {}
        response = await client.request(method, path, headers=other, **body)
        assert response.status_code == 404, path
    assert (await client.get("/meetings", headers=other)).json()["total"] == 0
    assert (await client.get("/action-items", headers=other)).json() == []


async def test_retry_reprocesses_a_failed_meeting(client, upload, auth, queue, deps, gemini):
    meeting_id = (await upload()).json()["id"]
    url = f"/meetings/{meeting_id}"
    assert (await client.post(f"{url}/retry", headers=auth)).status_code == 409

    gemini.errors["summarize"] = GeminiError("quota exceeded")
    assert await run_pipeline(uuid.UUID(meeting_id), deps) == MeetingStatus.failed
    response = await client.post(f"{url}/retry", headers=auth)
    assert response.status_code == 202
    assert response.json() == {"id": meeting_id, "status": "uploaded", "error_message": None}
    assert [str(i) for i in queue] == [meeting_id] * 2

    gemini.errors.clear()
    await run_pipeline(uuid.UUID(meeting_id), deps)
    status = (await client.get(f"{url}/status", headers=auth)).json()
    assert status == {"id": meeting_id, "status": "completed", "error_message": None}


async def test_queue_outage_leaves_a_retryable_meeting(client, upload, auth, monkeypatch):
    def unavailable(_):
        raise ConnectionError

    monkeypatch.setattr(meetings, "enqueue_meeting", unavailable)
    response = await upload()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "queue_unavailable"
    listed = (await client.get("/meetings", headers=auth)).json()["items"]
    assert [m["status"] for m in listed] == ["failed"]


async def test_delete_removes_items_and_audio(client, upload, auth, deps, upload_dir):
    meeting_id = (await upload()).json()["id"]
    await run_pipeline(uuid.UUID(meeting_id), deps)
    assert (await client.delete(f"/meetings/{meeting_id}", headers=auth)).status_code == 204
    assert (await client.get(f"/meetings/{meeting_id}", headers=auth)).status_code == 404
    assert (await client.get("/action-items", headers=auth)).json() == []
    assert list(upload_dir.iterdir()) == []


async def test_health_and_unknown_route(client):
    health = await client.get("/health")
    assert health.json() == {"status": "ok", "api": "ok", "database": "ok", "redis": "ok"}
    missing = await client.get("/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_webm_duration_from_blocks_when_header_has_none(tmp_path):
    def element(element_id, body):
        return bytes.fromhex(element_id) + struct.pack(">BI", 0x08, len(body)) + body

    unknown_size = b"\x01" + b"\xff" * 7
    block = b"\x81" + struct.pack(">h", 500) + b"\x80audio"
    data = (
        element("1a45dfa3", b"\0" * 5)
        + bytes.fromhex("18538067")
        + unknown_size
        + element("1549a966", element("2ad7b1", (1_000_000).to_bytes(3, "big")))
        + bytes.fromhex("1f43b675")
        + unknown_size
        + element("e7", (7_000).to_bytes(2, "big"))
        + element("a3", block)
    )
    path = tmp_path / "recording.webm"
    path.write_bytes(data)
    assert webm_duration(path) == 7.5
