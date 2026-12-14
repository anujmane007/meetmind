import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)

from app.models import ActionItemStatus, MeetingStatus, Priority

# --- Gemini structured output -------------------------------------------------
# These have no defaults, because every field should always be generated.


class TranscriptTurn(BaseModel):
    speaker: str
    timestamp: str = Field(description="Start of the turn as mm:ss")
    text: str


class Transcript(BaseModel):
    turns: list[TranscriptTurn]

    def as_text(self) -> str:
        return "\n".join(f"[{t.timestamp.strip('[]')}] {t.speaker}: {t.text}" for t in self.turns)


class MeetingSummary(BaseModel):
    summary: str
    key_decisions: list[str]


class ExtractedAction(BaseModel):
    task: str
    owner: str | None = Field(description="Person responsible, or null if not stated")
    deadline: str | None = Field(description="ISO date YYYY-MM-DD, or null if not stated")
    priority: Priority

    @field_validator("owner")
    @classmethod
    def blank_owner_is_none(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return None if value.lower() in {"", "null", "none"} else value[:200]

    @field_validator("deadline")
    @classmethod
    def invalid_deadline_is_none(cls, value: str | None) -> str | None:
        # One malformed date should not discard the whole extraction.
        try:
            return date.fromisoformat((value or "").strip()).isoformat()
        except ValueError:
            return None


class ExtractedActions(BaseModel):
    action_items: list[ExtractedAction]


# --- API ----------------------------------------------------------------------


def _normalize_email(value: str) -> str:
    return value.lower()


def _bcrypt_length(value: str) -> str:
    if len(value.encode()) > 72:
        raise ValueError("Password must be at most 72 bytes")
    return value


Email = Annotated[EmailStr, AfterValidator(_normalize_email)]


class RegisterRequest(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=8), AfterValidator(_bcrypt_length)]


class LoginRequest(BaseModel):
    email: Email
    password: str


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOut(OrmModel):
    id: uuid.UUID
    email: str
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class ActionItemOut(OrmModel):
    id: uuid.UUID
    meeting_id: uuid.UUID
    task: str
    owner: str | None
    deadline: date | None
    priority: Priority
    status: ActionItemStatus
    created_at: datetime


class ActionItemUpdate(BaseModel):
    """Omitted fields are unchanged; owner and deadline can be cleared with null."""

    model_config = ConfigDict(extra="forbid")

    status: ActionItemStatus | None = None
    owner: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    deadline: date | None = None
    priority: Priority | None = None

    @field_validator("status", "priority")
    @classmethod
    def not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("must not be null")
        return value

    @field_validator("owner")
    @classmethod
    def blank_is_null(cls, value: str | None) -> str | None:
        return value or None


class MeetingStatusOut(OrmModel):
    id: uuid.UUID
    status: MeetingStatus
    error_message: str | None


class MeetingListItem(MeetingStatusOut):
    title: str
    duration_seconds: float | None
    created_at: datetime
    completed_at: datetime | None


class MeetingOut(MeetingListItem):
    transcript: str | None
    summary: str | None
    key_decisions: list[str] | None
    notify_emails: list[str]
    action_items: list[ActionItemOut]


class MeetingPage(BaseModel):
    items: list[MeetingListItem]
    total: int
    page: int
    size: int
