"""Persistent G2 innings summaries and completed-match summaries.

Revision ID: 0008_innings_summaries
Revises: 0007_ai_usage_accounting
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_innings_summaries"
down_revision: str | None = "0007_ai_usage_accounting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE innings_summaries (
          cycle_id bigint NOT NULL REFERENCES match_cycles(id) ON DELETE CASCADE,
          summary_type text NOT NULL CHECK (summary_type IN ('innings', 'match')),
          innings smallint NOT NULL CHECK (
            (summary_type = 'match' AND innings = 0)
            OR (summary_type = 'innings' AND innings IN (1, 2))
          ),
          status text NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'in_progress', 'ready', 'fallback', 'unavailable')),
          attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
          next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          claim_token uuid,
          claimed_at timestamptz,
          source_seq integer NOT NULL CHECK (source_seq >= 0),
          headline text,
          summary_text text,
          facts jsonb NOT NULL,
          highlights jsonb,
          provider text,
          model text,
          validation_status text,
          last_error text,
          created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          ready_at timestamptz,
          PRIMARY KEY (cycle_id, summary_type, innings)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_innings_summaries_due
        ON innings_summaries (next_attempt_at ASC)
        WHERE status IN ('pending', 'in_progress')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_innings_summaries_due")
    op.execute("DROP TABLE IF EXISTS innings_summaries")
