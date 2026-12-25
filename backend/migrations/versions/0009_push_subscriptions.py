"""Web Push subscriptions and durable deduplicated notification delivery queue (BONUS-001).

Revision ID: 0009_push_subscriptions
Revises: 0008_innings_summaries
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_push_subscriptions"
down_revision: str | None = "0008_innings_summaries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE push_subscriptions (
          id uuid PRIMARY KEY,
          user_id uuid REFERENCES users(id) ON DELETE CASCADE,
          device_token_hash char(64) NOT NULL,
          endpoint text NOT NULL UNIQUE,
          endpoint_hash char(64) NOT NULL,
          p256dh text NOT NULL,
          auth text NOT NULL,
          match_id text NOT NULL DEFAULT 'demo',
          prefs jsonb NOT NULL,
          active boolean NOT NULL DEFAULT true,
          failure_count smallint NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
          created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          last_success_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_push_subscriptions_active_match
        ON push_subscriptions (match_id)
        WHERE active = true
        """
    )
    op.execute(
        """
        CREATE INDEX ix_push_subscriptions_user
        ON push_subscriptions (user_id)
        WHERE user_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE TABLE push_deliveries (
          event_key text NOT NULL,
          subscription_id uuid NOT NULL REFERENCES push_subscriptions(id) ON DELETE CASCADE,
          cycle_no integer NOT NULL CHECK (cycle_no >= 1),
          seq integer NOT NULL CHECK (seq >= 0),
          event_type text NOT NULL CHECK (
            event_type IN ('wicket', 'milestone', 'innings_end', 'match_result', 'new_match')
          ),
          payload jsonb NOT NULL,
          status text NOT NULL DEFAULT 'pending' CHECK (
            status IN ('pending', 'in_progress', 'sent', 'expired', 'failed')
          ),
          attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
          next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          claim_token uuid,
          claimed_at timestamptz,
          last_error text,
          created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          sent_at timestamptz,
          PRIMARY KEY (event_key, subscription_id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_push_deliveries_due
        ON push_deliveries (next_attempt_at ASC)
        WHERE status IN ('pending', 'in_progress')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_push_deliveries_due")
    op.execute("DROP TABLE IF EXISTS push_deliveries")
    op.execute("DROP INDEX IF EXISTS ix_push_subscriptions_user")
    op.execute("DROP INDEX IF EXISTS ix_push_subscriptions_active_match")
    op.execute("DROP TABLE IF EXISTS push_subscriptions")
