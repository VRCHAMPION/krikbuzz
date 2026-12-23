"""Live match stream: streams, cycles, deliveries, simulator lease, outbox and audit log.

Revision ID: 0003_live_match_stream
Revises: 0002_users_and_rate_counters
Create Date: 2026-12-23

Identity vocabulary used by these tables:
  public match id  match_streams.public_id ("demo"); lives forever
  match cycle      match_cycles.cycle_no: one simulated match, numbered from 1 per stream
  public sequence  balls.seq: gap-free per stream, never reset between cycles
  innings / over   balls.innings, balls.over_no (1-based, restart each innings)
  attempt / legal  balls.ball_in_over counts every attempt; balls.legal_in_over counts legal balls
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_live_match_stream"
down_revision: str | None = "0002_users_and_rate_counters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE match_streams (
          id          smallint PRIMARY KEY,
          public_id   text NOT NULL,
          simulated   boolean NOT NULL DEFAULT true,
          root_seed   bigint NOT NULL,
          last_seq    bigint NOT NULL DEFAULT 0,
          cycle_id    bigint,
          interval_ms integer NOT NULL DEFAULT 2800,
          last_ball_at timestamptz,
          created_at  timestamptz NOT NULL DEFAULT now(),
          updated_at  timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_match_streams_public_id UNIQUE (public_id),
          CONSTRAINT ck_match_streams_last_seq CHECK (last_seq >= 0),
          CONSTRAINT ck_match_streams_interval CHECK (interval_ms BETWEEN 500 AND 2900),
          CONSTRAINT ck_match_streams_public_id CHECK (public_id ~ '^[a-z0-9_-]{1,32}$')
        )
        """
    )
    op.execute(
        """
        CREATE TABLE simulator_leases (
          stream_id   smallint PRIMARY KEY REFERENCES match_streams (id),
          owner       text,
          epoch       bigint NOT NULL DEFAULT 0,
          expires_at  timestamptz,
          acquired_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE TABLE match_cycles (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          stream_id    smallint NOT NULL REFERENCES match_streams (id),
          cycle_no     integer NOT NULL,
          team_a_id    text NOT NULL,
          team_b_id    text NOT NULL,
          toss_winner_id text NOT NULL,
          toss_decision text NOT NULL,
          batting_first_id text NOT NULL,
          seed         numeric(20, 0) NOT NULL,  -- unsigned 64-bit
          status       text NOT NULL DEFAULT 'live',
          first_seq    bigint NOT NULL,
          last_seq     bigint,
          result       json,
          state        json NOT NULL,
          started_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
          ended_at     timestamptz,
          CONSTRAINT uq_match_cycles_stream_cycle UNIQUE (stream_id, cycle_no),
          CONSTRAINT ck_match_cycles_cycle_no CHECK (cycle_no >= 1),
          CONSTRAINT ck_match_cycles_teams CHECK (team_a_id <> team_b_id),
          CONSTRAINT ck_match_cycles_toss CHECK (toss_decision IN ('bat', 'bowl')),
          CONSTRAINT ck_match_cycles_status CHECK (status IN ('live', 'completed', 'abandoned')),
          CONSTRAINT ck_match_cycles_ended CHECK ((status = 'live') = (ended_at IS NULL)),
          CONSTRAINT ck_match_cycles_seq CHECK (first_seq >= 1 AND (last_seq IS NULL OR last_seq >= first_seq))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_match_cycles_one_live ON match_cycles (stream_id) "
        "WHERE status = 'live'"
    )
    op.execute(
        "ALTER TABLE match_streams ADD CONSTRAINT fk_match_streams_cycle "
        "FOREIGN KEY (cycle_id) REFERENCES match_cycles (id) DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute(
        """
        CREATE TABLE balls (
          stream_id    smallint NOT NULL REFERENCES match_streams (id),
          seq          bigint NOT NULL,
          cycle_id     bigint NOT NULL REFERENCES match_cycles (id),
          innings      smallint NOT NULL,
          over_no      smallint NOT NULL,
          ball_in_over smallint NOT NULL,
          legal_in_over smallint NOT NULL,
          legal_in_innings smallint NOT NULL,
          is_legal     boolean NOT NULL,
          batting_team_id text NOT NULL,
          batter_id    text NOT NULL,
          non_striker_id text NOT NULL,
          bowler_id    text NOT NULL,
          runs_bat     smallint NOT NULL,
          extra_type   text NOT NULL,
          extra_runs   smallint NOT NULL,
          total_runs   smallint NOT NULL,
          boundary     smallint,
          is_free_hit  boolean NOT NULL,
          wicket_kind  text,
          player_out_id text,
          score_runs   integer NOT NULL,
          score_wickets smallint NOT NULL,
          innings_end  text,
          ends_cycle   boolean NOT NULL DEFAULT false,
          created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
          payload      json NOT NULL,
          CONSTRAINT pk_balls PRIMARY KEY (stream_id, seq),
          CONSTRAINT ck_balls_seq CHECK (seq >= 1),
          CONSTRAINT ck_balls_innings CHECK (innings IN (1, 2)),
          CONSTRAINT ck_balls_over CHECK (over_no BETWEEN 1 AND 20),
          CONSTRAINT ck_balls_positions CHECK (
            ball_in_over >= 1 AND legal_in_over BETWEEN 0 AND 6 AND legal_in_innings BETWEEN 0 AND 120),
          CONSTRAINT ck_balls_players CHECK (batter_id <> non_striker_id),
          CONSTRAINT ck_balls_runs CHECK (
            runs_bat IN (0, 1, 2, 3, 4, 6) AND extra_runs BETWEEN 0 AND 5
            AND total_runs = runs_bat + extra_runs),
          CONSTRAINT ck_balls_extra CHECK (extra_type IN ('none', 'wide', 'no_ball', 'bye', 'leg_bye')),
          CONSTRAINT ck_balls_legal CHECK (is_legal = (extra_type NOT IN ('wide', 'no_ball'))),
          CONSTRAINT ck_balls_boundary CHECK (boundary IS NULL OR boundary IN (4, 6)),
          CONSTRAINT ck_balls_wicket CHECK ((wicket_kind IS NULL) = (player_out_id IS NULL)),
          CONSTRAINT ck_balls_score CHECK (score_runs >= 0 AND score_wickets BETWEEN 0 AND 10),
          CONSTRAINT ck_balls_innings_end CHECK (
            innings_end IS NULL OR innings_end IN ('all_out', 'overs_complete', 'target_reached'))
        ) WITH (fillfactor = 100)
        """
    )
    op.execute("CREATE INDEX ix_balls_cycle_over ON balls (cycle_id, innings, over_no)")
    op.execute(
        """
        CREATE TABLE ball_commentary (
          stream_id   smallint NOT NULL,
          seq         bigint NOT NULL,
          cycle_id    bigint NOT NULL,
          status      text NOT NULL DEFAULT 'pending',
          attempts    integer NOT NULL DEFAULT 0,
          next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          claim_token uuid,
          claimed_at  timestamptz,
          text        text,
          model       text,
          last_error  text,
          ready_at    timestamptz,
          CONSTRAINT pk_ball_commentary PRIMARY KEY (stream_id, seq),
          CONSTRAINT fk_ball_commentary_ball FOREIGN KEY (stream_id, seq) REFERENCES balls (stream_id, seq),
          CONSTRAINT ck_ball_commentary_status CHECK (
            status IN ('pending', 'in_progress', 'delayed', 'ready', 'unavailable')),
          CONSTRAINT ck_ball_commentary_text CHECK (
            (status = 'ready') = (text IS NOT NULL) AND (text IS NULL OR char_length(text) BETWEEN 1 AND 160))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_ball_commentary_pending ON ball_commentary (seq DESC) "
        "WHERE status IN ('pending', 'delayed', 'in_progress')"
    )
    op.execute(
        """
        CREATE TABLE outbox_events (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          stream_id    smallint NOT NULL REFERENCES match_streams (id),
          kind         text NOT NULL,
          payload      json NOT NULL,
          created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
          published_at timestamptz,
          attempts     smallint NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_outbox_unpublished ON outbox_events (id) WHERE published_at IS NULL"
    )
    op.execute(
        """
        CREATE TABLE ops_events (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          kind          text NOT NULL,
          actor_user_id uuid REFERENCES users (id),
          details       json NOT NULL DEFAULT '{}',
          created_at    timestamptz NOT NULL DEFAULT clock_timestamp()
        )
        """
    )
    op.execute("CREATE INDEX ix_ops_events_recent ON ops_events (kind, created_at DESC)")


def downgrade() -> None:
    for table in (
        "ops_events",
        "outbox_events",
        "ball_commentary",
        "balls",
    ):
        op.execute(f"DROP TABLE {table}")
    op.execute("ALTER TABLE match_streams DROP CONSTRAINT fk_match_streams_cycle")
    op.execute("DROP TABLE match_cycles")
    op.execute("DROP TABLE simulator_leases")
    op.execute("DROP TABLE match_streams")
