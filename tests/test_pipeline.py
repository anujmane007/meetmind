import uuid

import pytest

from app.models import MeetingStatus
from app.pipeline.graph import run_pipeline
from app.services.gemini_client import GeminiError
from tests.conftest import make_wav

ALL_CALLS = ["transcribe", "summarize", "extract_actions"]


@pytest.fixture
def get(client, auth):
    async def _get(meeting_id):
        return (await client.get(f"/meetings/{meeting_id}", headers=auth)).json()

    return _get


async def test_runs_all_nodes_and_saves_results(upload, deps, gemini, notifier, get):
    meeting_id = (await upload(notify_emails="team@example.com")).json()["id"]
    assert await run_pipeline(uuid.UUID(meeting_id), deps) == MeetingStatus.completed

    meeting = await get(meeting_id)
    assert meeting["status"] == "completed"
    assert meeting["completed_at"]
    assert meeting["transcript"].splitlines()[0] == (
        "[00:00] Asha: I will send the budget by Friday."
    )
    assert meeting["summary"] == "Budget and launch."
    assert meeting["key_decisions"] == ["Launch in May"]
    fields = ("task", "owner", "deadline", "priority", "status")
    assert sorted(tuple(item[f] for f in fields) for item in meeting["action_items"]) == [
        ("Book a room", None, None, "low", "open"),
        ("Send the budget", "Asha", "2026-05-01", "high", "open"),
    ]
    assert gemini.calls == ALL_CALLS
    [(report, emails)] = notifier.sent
    assert emails == ["team@example.com"]
    assert report.title == "Standup"
    assert len(report.action_items) == 2


@pytest.mark.parametrize("node", ALL_CALLS)
async def test_node_failure_marks_meeting_failed(upload, deps, gemini, notifier, get, node):
    meeting_id = (await upload()).json()["id"]
    gemini.errors[node] = GeminiError("Gemini is unavailable")
    assert await run_pipeline(uuid.UUID(meeting_id), deps) == MeetingStatus.failed

    meeting = await get(meeting_id)
    assert meeting["status"] == "failed"
    assert meeting["error_message"] == "Gemini is unavailable"
    assert gemini.calls == ALL_CALLS[: ALL_CALLS.index(node) + 1]
    assert notifier.sent == []


async def test_notification_failure_still_completes(upload, deps, notifier, get):
    meeting_id = (await upload()).json()["id"]
    notifier.error = OSError("smtp down")
    assert await run_pipeline(uuid.UUID(meeting_id), deps) == MeetingStatus.completed
    assert (await get(meeting_id))["status"] == "completed"


async def test_completed_meeting_is_skipped(upload, deps, gemini, notifier):
    meeting_id = uuid.UUID((await upload()).json()["id"])
    await run_pipeline(meeting_id, deps)
    await run_pipeline(meeting_id, deps)
    assert gemini.calls == ALL_CALLS
    assert len(notifier.sent) == 1


async def test_duplicate_audio_reuses_results(upload, deps, gemini, notifier, redis, get):
    first = (await upload()).json()["id"]
    await run_pipeline(uuid.UUID(first), deps)
    gemini.calls.clear()
    await redis.flushall()  # Prove the results come from the database.

    second = (await upload(title="Copy", notify_emails="new@example.com")).json()["id"]
    assert await run_pipeline(uuid.UUID(second), deps) == MeetingStatus.completed
    assert gemini.calls == []
    original, copy = await get(first), await get(second)
    for field in ("transcript", "summary", "key_decisions"):
        assert copy[field] == original[field]
    assert len(copy["action_items"]) == len(original["action_items"]) == 2
    report, emails = notifier.sent[-1]
    assert (report.title, emails) == ("Copy", ["new@example.com"])


async def test_results_are_not_copied_between_users(upload, login, deps, gemini, redis):
    await run_pipeline(uuid.UUID((await upload()).json()["id"]), deps)
    await redis.flushall()
    other = await upload(headers=await login("ben@example.com"))
    await run_pipeline(uuid.UUID(other.json()["id"]), deps)
    assert gemini.calls == ALL_CALLS * 2


async def test_retry_uses_cached_results(upload, deps, gemini, get):
    meeting_id = (await upload()).json()["id"]
    gemini.errors["extract_actions"] = GeminiError("down")
    await run_pipeline(uuid.UUID(meeting_id), deps)
    gemini.errors.clear()
    gemini.calls.clear()

    assert await run_pipeline(uuid.UUID(meeting_id), deps) == MeetingStatus.completed
    assert gemini.calls == ["extract_actions"]
    assert len((await get(meeting_id))["action_items"]) == 2


async def test_unexpected_errors_reach_celery(upload, deps, gemini):
    meeting_id = (await upload(make_wav(3))).json()["id"]
    gemini.errors["summarize"] = RuntimeError("bug")
    with pytest.raises(RuntimeError):
        await run_pipeline(uuid.UUID(meeting_id), deps)


async def test_meeting_deleted_during_processing(client, upload, auth, deps, gemini):
    meeting_id = (await upload()).json()["id"]
    original = gemini.summarize

    async def delete_then_summarize(transcript, ref):
        await client.delete(f"/meetings/{meeting_id}", headers=auth)
        return await original(transcript, ref)

    gemini.summarize = delete_then_summarize
    assert await run_pipeline(uuid.UUID(meeting_id), deps) is None
