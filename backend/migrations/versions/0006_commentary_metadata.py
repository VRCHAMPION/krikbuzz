"""Add commentary provider, latency, permanent failure count, and due-job index.

Revision ID: 0006_commentary_metadata
Revises: 0005_chat_messages
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_commentary_metadata"
down_revision: str | None = "0005_chat_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE ball_commentary
          ADD COLUMN permanent_failures smallint NOT NULL DEFAULT 0,
          ADD COLUMN provider text,
          ADD COLUMN latency_ms integer,
          ADD CONSTRAINT ck_ball_commentary_perm_failures
            CHECK (permanent_failures BETWEEN 0 AND 5),
          ADD CONSTRAINT ck_ball_commentary_latency
            CHECK (latency_ms IS NULL OR latency_ms >= 0)
        """
    )
    op.execute(
        "CREATE INDEX ix_ball_commentary_due "
        "ON ball_commentary (next_attempt_at, seq DESC) "
        "WHERE status IN ('pending', 'delayed', 'in_progress')"
    )
    op.execute(
        "CREATE INDEX ix_ball_commentary_ready_recent "
        "ON ball_commentary (stream_id, seq DESC) WHERE status = 'ready'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ball_commentary_ready_recent")
    op.execute("DROP INDEX IF EXISTS ix_ball_commentary_due")
    op.execute(
        """
        ALTER TABLE ball_commentary
          DROP CONSTRAINT IF EXISTS ck_ball_commentary_latency,
          DROP CONSTRAINT IF EXISTS ck_ball_commentary_perm_failures,
          DROP COLUMN IF EXISTS latency_ms,
          DROP COLUMN IF EXISTS provider,
          DROP COLUMN IF EXISTS permanent_failures
        """
    )
