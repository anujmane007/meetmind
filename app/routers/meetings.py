import asyncio
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import CurrentUser, SessionDep
from app.errors import ApiError, not_found
from app.models import Meeting, MeetingStatus, User
from app.rate_limit import limit_uploads
from app.schemas import Email, MeetingOut, MeetingPage, MeetingStatusOut
from app.services.storage import delete_audio, save_upload
from app.worker.tasks import enqueue_meeting

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/meetings", tags=["meetings"])

MAX_NOTIFY_EMAILS = 20
_email = TypeAdapter(Email)


def parse_emails(raw: str) -> list[str]:
    try:
        emails = [_email.validate_python(part.strip()) for part in raw.split(",") if part.strip()]
    except ValidationError:
        raise ApiError(
            422, "validation_error", "notify_emails must be comma-separated email addresses"
        ) from None
    unique = list(dict.fromkeys(emails))
    if len(unique) > MAX_NOTIFY_EMAILS:
        raise ApiError(
            422, "validation_error", f"notify_emails allows at most {MAX_NOTIFY_EMAILS} addresses"
        )
    return unique


async def get_owned_meeting(
    session: AsyncSession, user: User, meeting_id: uuid.UUID, *options
) -> Meeting:
    meeting = await session.scalar(
        select(Meeting)
        .where(Meeting.id == meeting_id, Meeting.user_id == user.id)
        .options(*options)
    )
    if meeting is None:
        raise not_found("Meeting")
    return meeting


async def _enqueue(session: AsyncSession, meeting: Meeting) -> None:
    try:
        # Publishing is blocking network I/O.
        await asyncio.to_thread(enqueue_meeting, meeting.id)
    except Exception as exc:
        logger.exception("Could not enqueue meeting %s", meeting.id)
        # Leave the meeting in a state the user can retry.
        meeting.status = MeetingStatus.failed
        meeting.error_message = "The processing queue was unavailable"
        await session.commit()
        raise ApiError(
            503, "queue_unavailable", "The meeting was saved but could not be queued. Retry it."
        ) from exc


@router.post(
    "",
    response_model=MeetingStatusOut,
    status_code=202,
    dependencies=[Depends(limit_uploads)],
)
async def create_meeting(
    user: CurrentUser,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(max_length=200)],
    notify_emails: Annotated[str, Form()] = "",
):
    title = " ".join(title.split())
    if not title:
        raise ApiError(422, "validation_error", "title must not be blank")
    emails = parse_emails(notify_emails)

    audio = await save_upload(file)
    meeting = Meeting(
        user_id=user.id,
        title=title,
        audio_path=audio.path.as_posix(),
        audio_sha256=audio.sha256,
        duration_seconds=audio.duration_seconds,
        notify_emails=emails,
    )
    session.add(meeting)
    try:
        await session.commit()
    except BaseException:
        await delete_audio(audio.path)
        raise
    await _enqueue(session, meeting)
    return meeting


@router.get("", response_model=MeetingPage)
async def list_meetings(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: MeetingStatus | None = None,
):
    query = select(Meeting).where(Meeting.user_id == user.id)
    if status is not None:
        query = query.where(Meeting.status == status)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(
        query.order_by(Meeting.created_at.desc(), Meeting.id).offset((page - 1) * size).limit(size)
    )
    return {"items": rows.all(), "total": total, "page": page, "size": size}


@router.get("/{meeting_id}", response_model=MeetingOut)
async def get_meeting(meeting_id: uuid.UUID, user: CurrentUser, session: SessionDep):
    return await get_owned_meeting(session, user, meeting_id, selectinload(Meeting.action_items))


@router.get("/{meeting_id}/status", response_model=MeetingStatusOut)
async def get_meeting_status(meeting_id: uuid.UUID, user: CurrentUser, session: SessionDep):
    return await get_owned_meeting(session, user, meeting_id)


@router.post("/{meeting_id}/retry", response_model=MeetingStatusOut, status_code=202)
async def retry_meeting(meeting_id: uuid.UUID, user: CurrentUser, session: SessionDep):
    meeting = await get_owned_meeting(session, user, meeting_id)
    # Conditional update, so two simultaneous retries cannot both enqueue.
    result = await session.execute(
        update(Meeting)
        .where(Meeting.id == meeting_id, Meeting.status == MeetingStatus.failed)
        .values(status=MeetingStatus.uploaded, error_message=None)
    )
    await session.commit()
    if result.rowcount == 0:
        raise ApiError(409, "not_failed", "Only failed meetings can be retried")
    await session.refresh(meeting)
    await _enqueue(session, meeting)
    return meeting


@router.delete("/{meeting_id}", status_code=204)
async def delete_meeting(meeting_id: uuid.UUID, user: CurrentUser, session: SessionDep):
    meeting = await get_owned_meeting(session, user, meeting_id)
    await session.delete(meeting)
    await session.commit()
    await delete_audio(meeting.audio_path)
    return Response(status_code=204)
