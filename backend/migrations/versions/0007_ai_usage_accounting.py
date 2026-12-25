"""Durable AI usage accounting and singleton atomic budget state.

Revision ID: 0007_ai_usage_accounting
Revises: 0006_commentary_metadata
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_ai_usage_accounting"
down_revision: str | None = "0006_commentary_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Singleton row locked FOR UPDATE during atomic multi-instance budget reservations.
    op.execute(
        """
        CREATE TABLE ai_budget_state (
          id smallint PRIMARY KEY CHECK (id = 1),
          total_spent_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (total_spent_usd >= 0),
          total_reserved_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (total_reserved_usd >= 0),
          updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("INSERT INTO ai_budget_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING")

    # Compact daily roll-up table (no raw prompts, user content, or unbounded per-ball rows).
    op.execute(
        """
        CREATE TABLE ai_usage_daily (
          usage_date date NOT NULL,
          provider text NOT NULL,
          deployment text NOT NULL,
          feature text NOT NULL,
          request_count integer NOT NULL DEFAULT 0 CHECK (request_count >= 0),
          success_count integer NOT NULL DEFAULT 0 CHECK (success_count >= 0),
          failure_count integer NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
          fallback_count integer NOT NULL DEFAULT 0 CHECK (fallback_count >= 0),
          retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
          cache_hit_count integer NOT NULL DEFAULT 0 CHECK (cache_hit_count >= 0),
          input_tokens bigint NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
          cached_input_tokens bigint NOT NULL DEFAULT 0 CHECK (cached_input_tokens >= 0),
          output_tokens bigint NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
          reasoning_tokens bigint NOT NULL DEFAULT 0 CHECK (reasoning_tokens >= 0),
          estimated_cost_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (estimated_cost_usd >= 0),
          reserved_cost_usd numeric(14, 6) NOT NULL DEFAULT 0 CHECK (reserved_cost_usd >= 0),
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (usage_date, provider, deployment, feature)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_ai_usage_daily_feature_date ON ai_usage_daily (feature, usage_date DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ai_usage_daily_feature_date")
    op.execute("DROP TABLE IF EXISTS ai_usage_daily")
    op.execute("DROP TABLE IF EXISTS ai_budget_state")
