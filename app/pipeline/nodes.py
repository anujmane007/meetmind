import logging
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import delete, update

from app.db import SessionFactory
from app.models import ActionItem, Meeting, MeetingStatus
from app.pipeline.state import PipelineState
from app.schemas import ExtractedActions, MeetingSummary, Transcript
from app.services.cache import cached
from app.services.gemini_client import (
    EXTRACT_PROMPT,
    SUMMARIZE_PROMPT,
    TRANSCRIBE_PROMPT,
    GeminiClient,
    GeminiError,
)
from app.services.notifier import MeetingReport, Notifier

logger = logging.getLogger(__name__)


class MeetingDeletedError(Exception):
    """The user deleted the meeting while it was being processed."""


@dataclass(frozen=True)
class PipelineDeps:
    sessions: SessionFactory
    redis: Redis
    gemini: GeminiClient
    notifier: Notifier


async def load_meeting(sessions: SessionFactory, meeting_id: str) -> Meeting:
    async with sessions() as session:
        meeting = await session.get(Meeting, uuid.UUID(meeting_id))
    if meeting is None:
        raise MeetingDeletedError(meeting_id)
    return meeting


async def update_meeting(sessions: SessionFactory, meeting_id: str, **values: Any) -> None:
    async with sessions() as session:
        result = await session.execute(
            update(Meeting).where(Meeting.id == uuid.UUID(meeting_id)).values(**values)
        )
        await session.commit()
    if result.rowcount == 0:
        raise MeetingDeletedError(meeting_id)


class PipelineNodes:
    """The four graph nodes.

    Expected Gemini failures end up in `state["error"]`. Anything else is raised,
    so that Celery can retry it.
    """

    def __init__(self, deps: PipelineDeps) -> None:
        self._deps = deps

    async def _start(self, state: PipelineState, status: MeetingStatus) -> None:
        logger.info("meeting=%s status=%s", state["meeting_id"], status)
        await update_meeting(self._deps.sessions, state["meeting_id"], status=status)

    async def transcribe(self, state: PipelineState) -> PipelineState:
        await self._start(state, MeetingStatus.transcribing)
        gemini, meeting_id = self._deps.gemini, state["meeting_id"]
        try:
            result = await cached(
                self._deps.redis,
                "transcribe",
                TRANSCRIBE_PROMPT + state["audio_sha256"],
                gemini.model,
                Transcript,
                lambda: gemini.transcribe(state["audio_path"], meeting_id),
            )
        except GeminiError as exc:
            return {"error": str(exc)}
        transcript = result.as_text()
        await update_meeting(self._deps.sessions, meeting_id, transcript=transcript)
        return {"transcript": transcript}

    async def summarize(self, state: PipelineState) -> PipelineState:
        await self._start(state, MeetingStatus.summarizing)
        gemini, meeting_id = self._deps.gemini, state["meeting_id"]
        transcript = state["transcript"]
        try:
            result = await cached(
                self._deps.redis,
                "summarize",
                SUMMARIZE_PROMPT + transcript,
                gemini.model,
                MeetingSummary,
                lambda: gemini.summarize(transcript, meeting_id),
            )
        except GeminiError as exc:
            return {"error": str(exc)}
        values = {"summary": result.summary, "key_decisions": result.key_decisions}
        await update_meeting(self._deps.sessions, meeting_id, **values)
        return values

    async def extract_actions(self, state: PipelineState) -> PipelineState:
        await self._start(state, MeetingStatus.extracting)
        gemini, meeting_id = self._deps.gemini, state["meeting_id"]
        transcript = state["transcript"]
        meeting = await load_meeting(self._deps.sessions, meeting_id)
        meeting_date = meeting.created_at.date()
        try:
            result = await cached(
                self._deps.redis,
                "extract_actions",
                f"{EXTRACT_PROMPT}{meeting_date}{transcript}",
                gemini.model,
                ExtractedActions,
                lambda: gemini.extract_actions(transcript, meeting_date, meeting_id),
            )
        except GeminiError as exc:
            return {"error": str(exc)}

        async with self._deps.sessions() as session:
            # Replace rows from an earlier attempt so retries don't duplicate them.
            await session.execute(delete(ActionItem).where(ActionItem.meeting_id == meeting.id))
            session.add_all(
                ActionItem(
                    meeting_id=meeting.id,
                    task=item.task,
                    owner=item.owner,
                    deadline=date.fromisoformat(item.deadline) if item.deadline else None,
                    priority=item.priority,
                )
                for item in result.action_items
            )
            await session.commit()
        return {"action_items": [item.model_dump(mode="json") for item in result.action_items]}

    async def notify(self, state: PipelineState) -> PipelineState:
        await self._start(state, MeetingStatus.notifying)
        meeting = await load_meeting(self._deps.sessions, state["meeting_id"])
        report = MeetingReport(
            title=meeting.title,
            summary=state["summary"] or "",
            key_decisions=state["key_decisions"],
            action_items=state["action_items"],
        )
        try:
            await self._deps.notifier.send(report, state["notify_emails"])
        except Exception:
            logger.exception("Notification failed for meeting %s", state["meeting_id"])
        return {}
