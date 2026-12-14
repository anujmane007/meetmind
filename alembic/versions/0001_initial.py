"""Initial schema

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

MEETING_STATUSES = (
    "uploaded",
    "transcribing",
    "summarizing",
    "extracting",
    "notifying",
    "completed",
    "failed",
)


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("hashed_password", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "meeting",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("audio_path", sa.String(500), nullable=False),
        sa.Column("audio_sha256", sa.String(64), nullable=False),
        sa.Column("duration_seconds", sa.Float()),
        sa.Column("status", sa.Enum(*MEETING_STATUSES, name="meeting_status"), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("transcript", sa.Text()),
        sa.Column("summary", sa.Text()),
        sa.Column("key_decisions", postgresql.JSONB()),
        sa.Column("notify_emails", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_meeting_user_id", "meeting", ["user_id"])
    op.create_index("ix_meeting_status", "meeting", ["status"])
    op.create_index("ix_meeting_audio_sha256", "meeting", ["audio_sha256"])
    op.create_table(
        "action_item",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "meeting_id",
            sa.Uuid(),
            sa.ForeignKey("meeting.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("owner", sa.String(200)),
        sa.Column("deadline", sa.Date()),
        sa.Column(
            "priority",
            sa.Enum("high", "medium", "low", name="action_item_priority"),
            nullable=False,
        ),
        sa.Column("status", sa.Enum("open", "done", name="action_item_status"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_action_item_meeting_id", "action_item", ["meeting_id"])


def downgrade() -> None:
    op.drop_table("action_item")
    op.drop_table("meeting")
    op.drop_table("user")
    for name in ("action_item_status", "action_item_priority", "meeting_status"):
        op.execute(f"DROP TYPE {name}")
