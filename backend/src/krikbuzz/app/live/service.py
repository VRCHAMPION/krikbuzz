"""The authoritative delivery transaction and the other writes to the live stream.

One delivery is one database transaction:

    lock the stream row -> check the lease (automatic ticks) -> load the committed state ->
    let the cricket engine play the next ball -> allocate seq = last_seq + 1 -> insert the
    delivery -> save the recoverable state -> commit.

Only after the commit does the caller publish anything, so a rolled-back delivery can never
reach a scoreboard. Because `seq` is allocated under the stream row lock, commit order equals
`seq` order and the log has no gaps.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.codec import decode_state, encode_state, recent_of
from krikbuzz.app.live.payload import ball_payload, compact, control_frame, result_payload
from krikbuzz.app.live.snapshot import build_snapshot
from krikbuzz.config import Settings
from krikbuzz.domain.cricket.engine import start_match
from krikbuzz.domain.cricket.errors import CricketError
from krikbuzz.domain.cricket.events import InningsCompleted, OverCompleted
from krikbuzz.domain.cricket.generation import make_cycle_setup, simulate_step
from krikbuzz.domain.cricket.models import MatchSetup
from krikbuzz.domain.cricket.state import MatchState, MatchStatus
from krikbuzz.domain.predictions import gate_from_innings
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.db import live
from krikbuzz.infra.db.engine import session_scope

log = logging.getLogger(__name__)


class LeadershipLost(Exception):
    """The automatic-simulator lease is no longer ours."""


class StreamNotReady(Exception):
    """The demo stream has not been initialised yet."""


@dataclass(frozen=True, slots=True)
class Lease:
    owner: str
    epoch: int


@dataclass(frozen=True, slots=True)
class TickResult:
    seq: int
    cycle_no: int
    payload_text: str  # the delivery object as stored; frames and history are derived from it
    interval_s: float
    cycle_completed: bool
    created_at: datetime
    outbox: list[tuple[int, str]] = field(default_factory=list)  # (outbox id, frame)


@dataclass(frozen=True, slots=True)
class DeliveryContext:
    """Passed to delivery hooks inside the delivery transaction (before commit)."""

    tx: AsyncSession
    seq: int
    cycle_id: int
    cycle_no: int
    innings: int
    over_no: int
    ball_in_over: int
    over_completed: bool
    over_runs: int | None
    over_complete: bool | None  # False when an innings ended mid-over
    innings_ended: bool
    innings_completed: int | None
    cycle_completed: bool
    payload: dict[str, Any]
    mode: str  # "auto" or "manual"
    outbox: list[tuple[int, str]] = field(default_factory=list)
    state: Any = None


@dataclass(frozen=True, slots=True)
class AbandonContext:
    """Passed to abandon hooks inside the `new_match` transaction (before commit)."""

    tx: AsyncSession
    cycle_id: int
    cycle_no: int
    reason: str
    outbox: list[tuple[int, str]] = field(default_factory=list)


DeliveryHook = Callable[[DeliveryContext], Awaitable[None]]
AbandonHook = Callable[[AbandonContext], Awaitable[None]]
# Extension points. Phase 07A voids pending predictions on cycle abandon; Phase 07B settles
# predictions in the delivery transaction and emits outbox frames post-commit; Phase 09 finds
# its work through the `ball_commentary` rows written with every delivery; Phase 13 queues
# wicket notifications.


def prediction_gate(state: MatchState) -> tuple[int, int]:
    """Authoritative `(innings, next_over_no)` derived directly from the committed MatchState."""
    inn = state.current_innings
    return gate_from_innings(
        innings_no=inn.number,
        over_no=inn.over_no,
        over_attempts=inn.over_attempts,
        ended=inn.ended,
    )


@dataclass(frozen=True, slots=True)
class MatchChange:
    cycle_no: int
    outbox: list[tuple[int, str]] = field(default_factory=list)  # (outbox id, frame)


@lru_cache(maxsize=8)
def _setup(cycle_no: int, root_seed: int) -> MatchSetup:
    return make_cycle_setup(cycle_no, root_seed)


class LiveService:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], settings: Settings, instance_id: str
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self.instance_id = instance_id
        self.delivery_hooks: list[DeliveryHook] = []
        self.abandon_hooks: list[AbandonHook] = []
        # (cycle_id, last_seq, state): saves decoding the stored state on every tick. It is only
        # trusted when it matches the locked stream row exactly, so another writer can never
        # leave it stale.
        self._cache: tuple[int, int, MatchState] | None = None

    # --- initialisation ---------------------------------------------------------------------

    async def initialize(self) -> None:
        """Create the demo stream and its first cycle. Idempotent and safe to run concurrently."""
        s = self._settings
        async with session_scope(self._sessions) as session:
            await live.ensure_stream(
                session, root_seed=s.simulator_seed, interval_ms=s.simulator_interval_ms
            )
            stream = await live.lock_stream(session)
            if stream.cycle_id is None:
                cycle_id, initial_state = await self._start_cycle(
                    session, stream.root_seed, 1, stream.last_seq + 1
                )
                gate_innings, gate_next_over = prediction_gate(initial_state)
                await live.update_stream(
                    session,
                    last_seq=stream.last_seq,
                    cycle_id=cycle_id,
                    last_ball_at=None,
                    innings=gate_innings,
                    next_over_no=gate_next_over,
                )
                log.info("demo_stream_created")

    async def _start_cycle(
        self, session: AsyncSession, root_seed: int, cycle_no: int, first_seq: int
    ) -> tuple[int, MatchState]:
        setup = _setup(cycle_no, root_seed)
        state = start_match(setup).state
        cycle_id = await live.insert_cycle(
            session,
            cycle_no=cycle_no,
            team_a_id=setup.team_a.id,
            team_b_id=setup.team_b.id,
            toss_winner_id=setup.toss_winner_id,
            toss_decision=setup.toss_decision.value,
            batting_first_id=setup.batting_first.id,
            seed=setup.seed,
            first_seq=first_seq,
            state=encode_state(state),
        )
        return cycle_id, state

    async def _load_state(self, session: AsyncSession, stream: live.StreamRow) -> MatchState:
        assert stream.cycle_id is not None
        cached = self._cache
        if cached and cached[0] == stream.cycle_id and cached[1] == stream.last_seq:
            return cached[2]
        cycle = await live.get_cycle(session, stream.cycle_id)
        setup = _setup(cycle.cycle_no, stream.root_seed)
        if setup.seed != cycle.seed:
            raise StreamNotReady("stored cycle seed does not match the configured teams")
        return decode_state(cycle.state, setup)

    # --- the delivery transaction -----------------------------------------------------------

    async def tick(
        self, *, lease: Lease | None = None, actor: uuid.UUID | None = None
    ) -> TickResult:
        """Generate and commit the next delivery. `lease` is given for automatic ticks (fenced);
        an administrator's manual step passes `actor` instead and takes the same row lock."""
        mode = "auto" if lease is not None else "manual"
        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            stream = await live.lock_stream(session)
            if lease is not None and not await live.lease_is_valid(
                session, lease.owner, lease.epoch
            ):
                raise LeadershipLost
            if stream.cycle_id is None:
                raise StreamNotReady
            state = await self._load_state(session, stream)
            step = simulate_step(state)  # CricketError here rolls everything back
            delivery = step.delivery
            assert delivery is not None
            new_state = step.state
            seq = stream.last_seq + 1
            cycle_no = state.cycle_no
            payload = ball_payload(
                public_id=stream.public_id,
                seq=seq,
                cycle_no=cycle_no,
                delivery=delivery,
                state=new_state,
                timestamp=stream.db_now,
            )
            payload_text = compact(payload)
            outcome = delivery.outcome
            await live.insert_ball(
                session,
                {
                    "stream_id": stream.id,
                    "seq": seq,
                    "cycle_id": stream.cycle_id,
                    "innings": delivery.innings,
                    "over_no": delivery.over_no,
                    "ball_in_over": delivery.ball_in_over,
                    "legal_in_over": delivery.legal_in_over,
                    "legal_in_innings": delivery.legal_in_innings,
                    "is_legal": delivery.is_legal,
                    "batting_team_id": delivery.batting_team_id,
                    "batter_id": delivery.striker_id,
                    "non_striker_id": delivery.non_striker_id,
                    "bowler_id": delivery.bowler_id,
                    "runs_bat": outcome.bat_runs,
                    "extra_type": outcome.extra.value,
                    "extra_runs": outcome.extra_runs,
                    "total_runs": delivery.total_runs,
                    "boundary": outcome.boundary,
                    "is_free_hit": delivery.is_free_hit,
                    "wicket_kind": outcome.wicket.kind.value if outcome.wicket else None,
                    "player_out_id": delivery.dismissed_id,
                    "score_runs": delivery.runs_after,
                    "score_wickets": delivery.wickets_after,
                    "innings_end": delivery.innings_end.value if delivery.innings_end else None,
                    "ends_cycle": new_state.status is MatchStatus.COMPLETED,
                    "created_at": stream.db_now,
                },
                payload_text,
            )
            completed = new_state.status is MatchStatus.COMPLETED
            over_event = next((e for e in step.events if isinstance(e, OverCompleted)), None)
            innings_event = next((e for e in step.events if isinstance(e, InningsCompleted)), None)
            hook_outbox: list[tuple[int, str]] = []
            context = DeliveryContext(
                tx=session,
                seq=seq,
                cycle_id=stream.cycle_id,
                cycle_no=cycle_no,
                innings=delivery.innings,
                over_no=delivery.over_no,
                ball_in_over=delivery.ball_in_over,
                over_completed=over_event is not None,
                over_runs=over_event.runs if over_event is not None else None,
                over_complete=over_event.complete if over_event is not None else None,
                innings_ended=delivery.innings_end is not None,
                innings_completed=innings_event.innings if innings_event is not None else None,
                cycle_completed=completed,
                payload=payload,
                mode=mode,
                outbox=hook_outbox,
                state=new_state,
            )
            for hook in self.delivery_hooks:
                await hook(context)

            next_state = new_state
            next_cycle_id = stream.cycle_id
            if completed:
                await live.finish_cycle(
                    session,
                    stream.cycle_id,
                    status="completed",
                    last_seq=seq,
                    result=result_payload(new_state),
                    state=encode_state(new_state),
                )
                next_cycle_id, next_state = await self._start_cycle(
                    session, stream.root_seed, cycle_no + 1, seq + 1
                )
            else:
                await live.save_cycle_state(session, stream.cycle_id, encode_state(new_state))
            gate_innings, gate_next_over = prediction_gate(next_state)
            await live.update_stream(
                session,
                last_seq=seq,
                cycle_id=next_cycle_id,
                last_ball_at=stream.db_now,
                innings=gate_innings,
                next_over_no=gate_next_over,
            )
            if mode == "manual":
                await live.record_ops_event(
                    session, "admin_step", actor=actor, details={"seq": seq}
                )
        # Committed. Only now may the new state be reused.
        self._cache = (next_cycle_id, seq, next_state)
        return TickResult(
            seq=seq,
            cycle_no=cycle_no,
            payload_text=payload_text,
            interval_s=stream.interval_ms / 1000,
            cycle_completed=completed,
            created_at=stream.db_now,
            outbox=hook_outbox,
        )

    # --- administrative changes (same row lock) ---------------------------------------------

    async def new_match(self, *, actor: uuid.UUID | None, reason: str = "admin") -> MatchChange:
        """Abandon the live cycle and start the next one. No delivery is created, so `seq`
        continues unbroken; history is untouched."""
        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            stream = await live.lock_stream(session)
            if stream.cycle_id is None:
                raise StreamNotReady
            cycle = await live.get_cycle(session, stream.cycle_id)
            last = stream.last_seq if stream.last_seq >= cycle.first_seq else None
            await live.finish_cycle(
                session, stream.cycle_id, status="abandoned", last_seq=last, result=None
            )
            hook_outbox: list[tuple[int, str]] = []
            abandon_ctx = AbandonContext(
                tx=session,
                cycle_id=stream.cycle_id,
                cycle_no=cycle.cycle_no,
                reason=reason,
                outbox=hook_outbox,
            )
            for abandon_hook in self.abandon_hooks:
                await abandon_hook(abandon_ctx)
            next_id, next_state = await self._start_cycle(
                session, stream.root_seed, cycle.cycle_no + 1, stream.last_seq + 1
            )
            gate_innings, gate_next_over = prediction_gate(next_state)
            await live.update_stream(
                session,
                last_seq=stream.last_seq,
                cycle_id=next_id,
                last_ball_at=None,
                innings=gate_innings,
                next_over_no=gate_next_over,
            )
            frames = [
                control_frame(
                    "match_transition",
                    event="cycle_abandoned",
                    cycle=cycle.cycle_no,
                    innings=None,
                    ballSeq=last,
                    result=None,
                ),
                control_frame(
                    "match_transition",
                    event="cycle_started",
                    cycle=cycle.cycle_no + 1,
                    innings=1,
                    ballSeq=None,
                    result=None,
                ),
            ]
            outbox = [
                *hook_outbox,
                *[(await live.insert_outbox(session, "match_transition", f), f) for f in frames],
            ]
            await live.record_ops_event(
                session,
                "new_match" if reason == "admin" else f"cycle_abandoned_{reason}",
                actor=actor,
                details={"abandoned": cycle.cycle_no, "started": cycle.cycle_no + 1},
            )
        self._cache = None
        return MatchChange(cycle.cycle_no + 1, outbox)

    async def set_interval(self, interval_ms: int, *, actor: uuid.UUID | None) -> None:
        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            stream = await live.lock_stream(session)
            assert stream.cycle_id is not None
            await live.update_stream(
                session,
                last_seq=stream.last_seq,
                cycle_id=stream.cycle_id,
                last_ball_at=None,
                interval_ms=interval_ms,
            )
            await live.record_ops_event(
                session, "set_interval", actor=actor, details={"intervalMs": interval_ms}
            )

    async def publish_outbox(self, ids: list[int]) -> None:
        async with session_scope(self._sessions) as session:
            await live.mark_outbox_published(session, ids)

    async def relay_stale_outbox(self, grace_s: float) -> list[str]:
        """Publish-on-behalf for rows whose original publisher died; returns the frames."""
        async with session_scope(self._sessions) as session:
            rows = await live.claim_stale_outbox(session, grace_s)
            if rows:
                await live.mark_outbox_published(session, [r[0] for r in rows])
            await live.purge_outbox(session)
        return [r[1] for r in rows]

    # --- lease ------------------------------------------------------------------------------

    async def acquire_lease(self) -> Lease | None:
        async with session_scope(self._sessions) as session:
            epoch = await live.acquire_lease(session, self.instance_id, self._settings.lease_ttl_s)
        return Lease(self.instance_id, epoch) if epoch is not None else None

    async def renew_lease(self, lease: Lease) -> bool:
        async with session_scope(self._sessions) as session:
            return await live.renew_lease(
                session, lease.owner, lease.epoch, self._settings.lease_ttl_s
            )

    async def release_lease(self, lease: Lease) -> None:
        async with session_scope(self._sessions) as session:
            await live.release_lease(session, lease.owner, lease.epoch)

    # --- reads ------------------------------------------------------------------------------

    async def interval_and_age(self) -> tuple[float, float | None]:
        async with self._sessions() as session:
            stream = await live.read_stream(session)
        if stream is None:
            raise StreamNotReady
        return stream.interval_ms / 1000, stream.age_s

    async def snapshot(self) -> dict[str, Any]:
        async with self._sessions() as session:
            rows = await live.read_snapshot_rows(session)
            if rows is None:
                raise StreamNotReady
            stream, cycle = rows.stream, rows.cycle
            state = decode_state(cycle.state, _setup(cycle.cycle_no, stream.root_seed))
            recent = recent_of(state)
            recent_seqs = [stream.last_seq - (len(recent) - 1 - i) for i in range(len(recent))]
            cmap = await commentary_db.fetch_commentary_map(session, recent_seqs)
        return build_snapshot(
            public_id=stream.public_id,
            simulated=stream.simulated,
            cycle_no=cycle.cycle_no,
            cycle_status=cycle.status,
            cycle_first_seq=cycle.first_seq,
            started_at=cycle.started_at,
            latest_seq=stream.last_seq,
            last_ball_at=stream.last_ball_at,
            state=state,
            previous=rows.previous_result,
            gate_innings=stream.innings,
            gate_next_over=stream.next_over_no,
            commentary_map=cmap,
        )

    async def freshness(self) -> dict[str, Any]:
        async with self._sessions() as session:
            stream = await live.read_stream(session)
        if stream is None:
            raise StreamNotReady
        return {
            "latestSeq": stream.last_seq,
            "lastBallAt": stream.last_ball_at,
            "serverTime": stream.db_now,
            "ageMs": None if stream.age_s is None else int(stream.age_s * 1000),
        }

    async def admin_status(self) -> dict[str, Any]:
        async with self._sessions() as session:
            rows = await live.read_snapshot_rows(session)
            lease = await live.read_lease(session)
        if rows is None:
            raise StreamNotReady
        return {
            "leader": lease["owner"],
            "epoch": lease["epoch"],
            "intervalMs": rows.stream.interval_ms,
            "cycle": rows.cycle.cycle_no,
            "latestSeq": rows.stream.last_seq,
            "lastBallAt": rows.stream.last_ball_at,
            "thisInstance": self.instance_id,
        }


def is_domain_failure(exc: BaseException) -> bool:
    return isinstance(exc, CricketError)
