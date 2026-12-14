from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.genai import errors, types

from app.config import get_settings
from app.schemas import ExtractedAction
from app.services import gemini_client, notifier
from app.services.gemini_client import GeminiClient, GeminiError
from app.services.notifier import MeetingReport, Notifier, build_email, build_slack_text

REPORT = MeetingReport(
    title="Plan\r\nBcc: evil@example.com",
    summary="<script>alert(1)</script>",
    key_decisions=["Ship & celebrate"],
    action_items=[{"task": "Ship", "owner": None, "deadline": None, "priority": "high"}],
)


def api_error(code):
    return errors.APIError(code, {"error": {"message": "nope", "status": "X"}})


def response(text, finish_reason=types.FinishReason.STOP):
    return SimpleNamespace(
        text=text,
        usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=5, total_token_count=15
        ),
        candidates=[SimpleNamespace(finish_reason=finish_reason)],
    )


@pytest.fixture
def sdk():
    active = types.File(name="files/1", state=types.FileState.ACTIVE)
    processing = types.File(name="files/1", state=types.FileState.PROCESSING)
    files = SimpleNamespace(
        upload=AsyncMock(return_value=processing),
        get=AsyncMock(side_effect=[processing, active]),
        delete=AsyncMock(),
    )
    return SimpleNamespace(files=files, models=SimpleNamespace(generate_content=AsyncMock()))


@pytest.fixture
def client(sdk, monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "test")
    monkeypatch.setattr(gemini_client, "wait_exponential_jitter", lambda **_: lambda _: 0)
    monkeypatch.setattr(gemini_client, "FILE_POLL_INTERVAL", 0)
    return GeminiClient(client=SimpleNamespace(aio=sdk))


SUMMARY = '{"summary": "Hi", "key_decisions": []}'


async def test_retries_temporary_errors(client, sdk, caplog):
    caplog.set_level("INFO")
    sdk.models.generate_content.side_effect = [api_error(429), api_error(503), response(SUMMARY)]
    assert (await client.summarize("text", "m1")).summary == "Hi"
    assert "call=summarize meeting=m1 prompt=10 output=5 total=15" in caplog.text
    assert sdk.models.generate_content.call_args.kwargs["model"] == "test-model"


@pytest.mark.parametrize(("code", "attempts"), [(500, 4), (400, 1)])
async def test_gives_up(client, sdk, code, attempts):
    sdk.models.generate_content.side_effect = api_error(code)
    with pytest.raises(GeminiError, match=str(code)):
        await client.summarize("text", "m1")
    assert sdk.models.generate_content.call_count == attempts


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (response("not json"), "invalid"),
        (response(None), "invalid"),
        (response('{"summary": "H', types.FinishReason.MAX_TOKENS), "cut off"),
    ],
)
async def test_bad_responses(client, sdk, result, message):
    sdk.models.generate_content.return_value = result
    with pytest.raises(GeminiError, match=message):
        await client.summarize("text", "m1")


async def test_transcribe_waits_for_the_file_and_deletes_it(client, sdk, tmp_path):
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"audio")
    turn = '{"speaker": "Speaker 1", "timestamp": "[00:01]", "text": "Hello"}'
    sdk.models.generate_content.return_value = response(f'{{"turns": [{turn}]}}')
    transcript = await client.transcribe(str(audio), "m1")
    assert transcript.as_text() == "[00:01] Speaker 1: Hello"
    assert sdk.files.get.call_count == 2
    sdk.files.delete.assert_awaited_once_with(name="files/1")


async def test_silent_recording_fails_and_file_is_deleted(client, sdk, tmp_path):
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"audio")
    sdk.models.generate_content.return_value = response('{"turns": []}')
    with pytest.raises(GeminiError, match="No speech"):
        await client.transcribe(str(audio), "m1")
    sdk.files.delete.assert_awaited_once()


async def test_missing_api_key():
    with pytest.raises(GeminiError, match="GEMINI_API_KEY"):
        await GeminiClient().summarize("text", "m1")


def test_extracted_action_cleans_up_values():
    action = ExtractedAction(task="x", owner=" ", deadline="next Friday", priority="low")
    assert (action.owner, action.deadline) == (None, None)


def test_email_is_escaped_and_has_no_injected_headers():
    message = build_email(REPORT, "me@example.com", ["a@example.com"])
    assert message["Bcc"] is None
    html = message.get_body(("html",)).get_content()
    assert "<script>" not in html
    assert "Unassigned" in html
    assert "Ship &amp; celebrate" in html


def test_slack_text_is_escaped():
    assert "&lt;script&gt;" in build_slack_text(REPORT)


async def test_unconfigured_channels_are_skipped(caplog):
    await Notifier().send(REPORT, ["a@example.com"])
    assert "SMTP is not configured" in caplog.text
    assert "Slack is not configured" in caplog.text


async def test_channel_failure_is_contained_and_does_not_leak_the_url(caplog, monkeypatch):
    monkeypatch.setattr(get_settings(), "slack_webhook_url", "http://localhost:1/SECRET")
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    monkeypatch.setattr(get_settings(), "smtp_from", "me@example.com")
    send = AsyncMock(side_effect=OSError)
    monkeypatch.setattr(notifier.aiosmtplib, "send", send)
    await Notifier().send(REPORT, ["a@example.com"])
    send.assert_awaited_once()
    assert "email notification failed" in caplog.text
    assert "Slack notification failed" in caplog.text
    assert "SECRET" not in caplog.text
