from typing import Any, TypedDict


class PipelineState(TypedDict, total=False):
    meeting_id: str
    audio_path: str
    audio_sha256: str
    transcript: str | None
    summary: str | None
    key_decisions: list[str]
    action_items: list[dict[str, Any]]
    notify_emails: list[str]
    error: str | None
