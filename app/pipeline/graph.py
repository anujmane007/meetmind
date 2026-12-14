import logging
import time
import uuid
from itertools import pairwise

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models import ActionItem, Meeting, MeetingStatus, utcnow
from app.pipeline.nodes import MeetingDeletedError, PipelineDeps, PipelineNodes, update_meeting
from app.pipeline.state import PipelineState

logger = logging.getLogger(__name__)


def build_graph(deps: PipelineDeps) -> CompiledStateGraph:
    """transcribe -> summarize -> extract_actions -> notify -> END, stopping on error."""
    nodes = PipelineNodes(deps)
    steps = [nodes.transcribe, nodes.summarize, nodes.extract_actions, nodes.notify]
    names = [step.__name__ for step in steps]

    graph = StateGraph(PipelineState)
    for name, step in zip(names, steps, strict=True):
        graph.add_node(name, step)
    graph.add_edge(START, names[0])
    for current, following in pairwise(names):
        graph.add_conditional_edges(
            current,
            lambda state, following=following: END if state.get("error") else following,
            [following, END],
        )
    graph.add_edge(names[-1], END)
    return graph.compile()


async def run_pipeline(meeting_id: uuid.UUID, deps: PipelineDeps) -> MeetingStatus | None:
    """Process one meeting and return its final status, or None if it was deleted.

    Does nothing for a meeting that is already completed.
    """
    started = time.monotonic()
    async with deps.sessions() as session:
        meeting = await session.get(Meeting, meeting_id)
    if meeting is None:
        return None
    if meeting.status == MeetingStatus.completed:
        return MeetingStatus.completed

    state: PipelineState = {
        "meeting_id": str(meeting_id),
        "audio_path": meeting.audio_path,
        "audio_sha256": meeting.audio_sha256,
        "notify_emails": meeting.notify_emails,
        "error": None,
    }
    try:
        copied = await _reuse_duplicate(meeting, deps)
        if copied is not None:
            logger.info("meeting=%s reused an identical recording", meeting_id)
            await PipelineNodes(deps).notify({**state, **copied})
        else:
            state = await build_graph(deps).ainvoke(state)

        if state.get("error"):
            await mark_failed(meeting_id, state["error"], deps)
            return MeetingStatus.failed
        await update_meeting(
            deps.sessions,
            str(meeting_id),
            status=MeetingStatus.completed,
            completed_at=utcnow(),
            error_message=None,
        )
    except MeetingDeletedError:
        logger.info("meeting=%s was deleted during processing", meeting_id)
        return None
    logger.info("meeting=%s status=completed seconds=%.1f", meeting_id, time.monotonic() - started)
    return MeetingStatus.completed


async def mark_failed(meeting_id: uuid.UUID, message: str, deps: PipelineDeps) -> None:
    logger.error("meeting=%s status=failed error=%s", meeting_id, message)
    await update_meeting(
        deps.sessions, str(meeting_id), status=MeetingStatus.failed, error_message=message
    )


async def _reuse_duplicate(meeting: Meeting, deps: PipelineDeps) -> PipelineState | None:
    """Copy results from the user's earlier meeting with the same audio, if any."""
    with_items = selectinload(Meeting.action_items)
    async with deps.sessions() as session:
        source = await session.scalar(
            select(Meeting)
            .where(
                Meeting.user_id == meeting.user_id,
                Meeting.audio_sha256 == meeting.audio_sha256,
                Meeting.status == MeetingStatus.completed,
                Meeting.id != meeting.id,
            )
            .order_by(Meeting.completed_at.desc())
            .limit(1)
            .options(with_items)
        )
        if source is None:
            return None
        target = await session.get(Meeting, meeting.id, options=[with_items])
        if target is None:
            raise MeetingDeletedError(str(meeting.id))
        target.transcript = source.transcript
        target.summary = source.summary
        target.key_decisions = source.key_decisions
        # The copies start as open, whatever happened to the originals.
        target.action_items = [
            ActionItem(
                task=item.task, owner=item.owner, deadline=item.deadline, priority=item.priority
            )
            for item in source.action_items
        ]
        await session.commit()
        return {
            "summary": source.summary,
            "key_decisions": source.key_decisions or [],
            "action_items": [
                {
                    "task": item.task,
                    "owner": item.owner,
                    "deadline": item.deadline.isoformat() if item.deadline else None,
                    "priority": item.priority.value,
                }
                for item in source.action_items
            ],
        }
