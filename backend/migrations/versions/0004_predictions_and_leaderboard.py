"""Predictions, leaderboard totals and authoritative prediction gate on match_streams.

Revision ID: 0004_predictions_and_leaderboard
Revises: 0003_live_match_stream
Create Date: 2026-12-23
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_predictions_and_leaderboard"
down_revision: str | None = "0003_live_match_stream"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _backfill_prediction_gate() -> None:
    """Populate `match_streams.(innings, next_over_no)` from the active cycle's state JSON."""
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            """
            SELECT s.id, c.state
            FROM match_streams s
            JOIN match_cycles c ON c.id = s.cycle_id
            WHERE s.cycle_id IS NOT NULL
            """
        )
    ).all()
    for stream_id, raw_state in rows:
        state = json.loads(raw_state) if isinstance(raw_state, str) else raw_state
        innings_list = state.get("innings") or []
        if not innings_list:
            continue
        current = innings_list[-1]
        innings_no = int(current["number"])
        over_no = int(current["over_no"])
        over_attempts = int(current["over_attempts"])
        ended = current.get("ended")
        if ended is not None:
            next_over_no = 21
        elif over_attempts > 0:
            next_over_no = min(over_no + 1, 21)
        else:
            next_over_no = min(max(over_no, 1), 21)
        conn.execute(
            sa.text(
                "UPDATE match_streams SET innings = :innings, next_over_no = :next_over "
                "WHERE id = :id"
            ),
            {"id": stream_id, "innings": innings_no, "next_over": next_over_no},
        )


def upgrade() -> None:
    # Add nullable gate columns first, backfill from real persisted state, then tighten.
    op.execute(
        """
        ALTER TABLE match_streams
          ADD COLUMN innings smallint,
          ADD COLUMN next_over_no smallint
        """
    )
    _backfill_prediction_gate()
    op.execute(
        """
        UPDATE match_streams
        SET innings = COALESCE(innings, 1),
            next_over_no = COALESCE(next_over_no, 1)
        WHERE innings IS NULL OR next_over_no IS NULL
        """
    )
    op.execute(
        """
        ALTER TABLE match_streams
          ALTER COLUMN innings SET DEFAULT 1,
          ALTER COLUMN innings SET NOT NULL,
          ALTER COLUMN next_over_no SET DEFAULT 1,
          ALTER COLUMN next_over_no SET NOT NULL,
          ADD CONSTRAINT ck_match_streams_innings CHECK (innings IN (1, 2)),
          ADD CONSTRAINT ck_match_streams_next_over CHECK (next_over_no BETWEEN 1 AND 21)
        """
    )

    op.execute(
        """
        CREATE TABLE predictions (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          stream_id     smallint NOT NULL REFERENCES match_streams (id),
          user_id       uuid NOT NULL REFERENCES users (id),
          cycle_id      bigint NOT NULL REFERENCES match_cycles (id),
          innings       smallint NOT NULL,
          over_no       smallint NOT NULL,
          bucket        text NOT NULL,
          status        text NOT NULL DEFAULT 'pending',
          truncated     boolean NOT NULL DEFAULT false,
          actual_runs   smallint,
          actual_bucket text,
          points        smallint,
          void_reason   text,
          created_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
          settled_at    timestamptz,
          CONSTRAINT uq_predictions_user_cycle_innings_over
            UNIQUE (user_id, cycle_id, innings, over_no),
          CONSTRAINT ck_predictions_innings CHECK (innings IN (1, 2)),
          CONSTRAINT ck_predictions_over_no CHECK (over_no BETWEEN 1 AND 20),
          CONSTRAINT ck_predictions_bucket CHECK (bucket IN ('0-5', '6-10', '11+')),
          CONSTRAINT ck_predictions_status CHECK (status IN ('pending', 'settled', 'void')),
          CONSTRAINT ck_predictions_actual_runs CHECK (actual_runs IS NULL OR actual_runs >= 0),
          CONSTRAINT ck_predictions_actual_bucket CHECK (
            actual_bucket IS NULL OR actual_bucket IN ('0-5', '6-10', '11+')
          ),
          CONSTRAINT ck_predictions_points CHECK (points IS NULL OR points IN (0, 3, 10)),
          CONSTRAINT ck_predictions_void_reason CHECK (
            void_reason IS NULL OR void_reason IN ('innings_ended', 'cycle_abandoned')
          ),
          CONSTRAINT ck_predictions_state CHECK (
            (status = 'pending'
              AND actual_runs IS NULL
              AND actual_bucket IS NULL
              AND points IS NULL
              AND void_reason IS NULL
              AND settled_at IS NULL
              AND truncated = false)
            OR (status = 'settled'
              AND actual_runs IS NOT NULL
              AND actual_bucket IS NOT NULL
              AND points IS NOT NULL
              AND void_reason IS NULL
              AND settled_at IS NOT NULL)
            OR (status = 'void'
              AND actual_runs IS NULL
              AND actual_bucket IS NULL
              AND points IS NULL
              AND void_reason IS NOT NULL
              AND settled_at IS NOT NULL
              AND truncated = false)
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_predictions_pending_over ON predictions (cycle_id, innings, over_no) "
        "WHERE status = 'pending'"
    )
    op.execute(
        "CREATE INDEX ix_predictions_cycle_settled ON predictions (cycle_id, user_id) "
        "WHERE status = 'settled'"
    )
    op.execute("CREATE INDEX ix_predictions_user_recent ON predictions (user_id, id DESC)")

    op.execute(
        """
        CREATE TABLE leaderboard_totals (
          stream_id  smallint NOT NULL REFERENCES match_streams (id),
          user_id    uuid NOT NULL REFERENCES users (id),
          points     integer NOT NULL DEFAULT 0,
          settled    integer NOT NULL DEFAULT 0,
          exact      integer NOT NULL DEFAULT 0,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_leaderboard_totals PRIMARY KEY (stream_id, user_id),
          CONSTRAINT ck_leaderboard_totals_points CHECK (points >= 0),
          CONSTRAINT ck_leaderboard_totals_settled CHECK (settled >= 0),
          CONSTRAINT ck_leaderboard_totals_exact CHECK (exact >= 0 AND exact <= settled)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_leaderboard_totals_rank "
        "ON leaderboard_totals (stream_id, points DESC, user_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE leaderboard_totals")
    op.execute("DROP TABLE predictions")
    op.execute(
        """
        ALTER TABLE match_streams
          DROP CONSTRAINT ck_match_streams_next_over,
          DROP CONSTRAINT ck_match_streams_innings,
          DROP COLUMN next_over_no,
          DROP COLUMN innings
        """
    )
