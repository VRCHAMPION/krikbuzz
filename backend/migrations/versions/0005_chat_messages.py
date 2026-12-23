"""Persistent fan chat messages with commit-ordered approved sequence and rolling rate-limit index.

Revision ID: 0005_chat_messages
Revises: 0004_predictions_and_leaderboard
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_chat_messages"
down_revision: str | None = "0004_predictions_and_leaderboard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE chat_messages (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          stream_id    smallint NOT NULL REFERENCES match_streams (id),
          cycle_id     bigint REFERENCES match_cycles (id),
          user_id      uuid NOT NULL REFERENCES users (id),
          text         text,
          status       text NOT NULL DEFAULT 'pending',
          category     text,
          provider     text,
          latency_ms   integer,
          approved_seq bigint,
          received_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
          decided_at   timestamptz,
          CONSTRAINT ck_chat_messages_status CHECK (
            status IN ('pending', 'approved', 'rejected')
          ),
          CONSTRAINT ck_chat_messages_category CHECK (
            category IS NULL OR category IN (
              'none', 'harassment', 'hate', 'sexual',
              'threat', 'self_harm', 'personal_data', 'spam'
            )
          ),
          CONSTRAINT ck_chat_messages_latency CHECK (
            latency_ms IS NULL OR latency_ms >= 0
          ),
          CONSTRAINT ck_chat_messages_approved_text CHECK (
            status <> 'approved' OR (text IS NOT NULL AND char_length(text) BETWEEN 1 AND 280)
          ),
          CONSTRAINT ck_chat_messages_approved_seq CHECK (
            (status = 'approved') = (approved_seq IS NOT NULL)
          ),
          CONSTRAINT ck_chat_messages_approved_seq_pos CHECK (
            approved_seq IS NULL OR approved_seq >= 1
          ),
          CONSTRAINT ck_chat_messages_decided CHECK (
            (status = 'pending' AND decided_at IS NULL)
            OR (status IN ('approved', 'rejected') AND decided_at IS NOT NULL)
          ),
          CONSTRAINT ck_chat_messages_rejected_category CHECK (
            status <> 'rejected' OR (category IS NOT NULL AND category <> 'none')
          )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_chat_messages_approved_seq "
        "ON chat_messages (stream_id, approved_seq) WHERE status = 'approved'"
    )
    op.execute(
        "CREATE INDEX ix_chat_messages_history "
        "ON chat_messages (stream_id, approved_seq DESC) WHERE status = 'approved'"
    )
    op.execute("CREATE INDEX ix_chat_messages_rate ON chat_messages (user_id, received_at DESC)")
    op.execute(
        "CREATE INDEX ix_chat_messages_pending "
        "ON chat_messages (received_at) WHERE status = 'pending'"
    )
    op.execute(
        "CREATE INDEX ix_chat_messages_rejected_recent "
        "ON chat_messages (decided_at DESC) WHERE status = 'rejected'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE chat_messages")
