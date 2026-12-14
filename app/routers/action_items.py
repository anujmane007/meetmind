import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.auth import CurrentUser, SessionDep
from app.errors import not_found
from app.models import ActionItem, ActionItemStatus, Meeting, Priority
from app.schemas import ActionItemOut, ActionItemUpdate

router = APIRouter(prefix="/action-items", tags=["action items"])


@router.get("", response_model=list[ActionItemOut])
async def list_action_items(
    user: CurrentUser,
    session: SessionDep,
    status: ActionItemStatus | None = None,
    owner: str | None = None,
    priority: Priority | None = None,
):
    query = select(ActionItem).join(Meeting).where(Meeting.user_id == user.id)
    if status is not None:
        query = query.where(ActionItem.status == status)
    if owner:
        query = query.where(ActionItem.owner.icontains(owner, autoescape=True))
    if priority is not None:
        query = query.where(ActionItem.priority == priority)
    rows = await session.scalars(
        query.order_by(ActionItem.deadline.asc().nulls_last(), ActionItem.created_at)
    )
    return rows.all()


@router.patch("/{item_id}", response_model=ActionItemOut)
async def update_action_item(
    item_id: uuid.UUID, body: ActionItemUpdate, user: CurrentUser, session: SessionDep
):
    item = await session.scalar(
        select(ActionItem).join(Meeting).where(ActionItem.id == item_id, Meeting.user_id == user.id)
    )
    if item is None:
        raise not_found("Action item")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    await session.commit()
    return item
