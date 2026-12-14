import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator

from celery import Task

from app.db import make_session_factory, make_worker_engine
from app.pipeline.graph import mark_failed, run_pipeline
from app.pipeline.nodes import MeetingDeletedError, PipelineDeps
from app.services.cache import make_redis
from app.services.gemini_client import GeminiClient
from app.services.notifier import Notifier
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)

# Just under the hard task_time_limit, which kills the process before it could
# record the failure.
PIPELINE_TIMEOUT = 14 * 60


@contextlib.asynccontextmanager
async def worker_deps() -> AsyncIterator[PipelineDeps]:
    """Connections that belong to the event loop of a single task."""
    engine, redis, gemini = make_worker_engine(), make_redis(), GeminiClient()
    try:
        yield PipelineDeps(make_session_factory(engine), redis, gemini, Notifier())
    finally:
        await gemini.aclose()
        await redis.aclose()
        await engine.dispose()


async def _process(meeting_id: uuid.UUID) -> None:
    async with worker_deps() as deps:
        timeout = asyncio.timeout(PIPELINE_TIMEOUT)
        try:
            async with timeout:
                await run_pipeline(meeting_id, deps)
        except TimeoutError:
            if not timeout.expired():
                raise
            with contextlib.suppress(MeetingDeletedError):
                await mark_failed(meeting_id, "Processing took too long", deps)


async def _give_up(meeting_id: uuid.UUID) -> None:
    async with worker_deps() as deps:
        with contextlib.suppress(MeetingDeletedError):
            await mark_failed(meeting_id, "Processing failed unexpectedly", deps)


@celery_app.task(
    bind=True,
    name="process_meeting",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def process_meeting(self: Task, meeting_id: str) -> None:
    try:
        asyncio.run(_process(uuid.UUID(meeting_id)))
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            asyncio.run(_give_up(uuid.UUID(meeting_id)))
            raise
        logger.exception("meeting=%s unexpected error; retrying", meeting_id)
        raise self.retry(exc=exc, countdown=10 * 2**self.request.retries) from exc


def enqueue_meeting(meeting_id: uuid.UUID) -> None:
    process_meeting.delay(str(meeting_id))
