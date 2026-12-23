"""Transaction-safe prediction submission, settlement, voiding, reconciliation and leaderboards."""

import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.payload import control_frame, iso
from krikbuzz.app.live.service import AbandonContext, DeliveryContext
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.domain.predictions import (
    classify_bucket,
    compute_accuracy,
    compute_streaks,
    derive_outcome_counts,
    is_over_open,
)
from krikbuzz.errors import AppError
from krikbuzz.infra.db import live
from krikbuzz.infra.db import predictions as predictions_db
from krikbuzz.infra.db.predictions import LeaderboardRow, PredictionRow

PREDICTION_RATE_LIMIT = 30
PREDICTION_RATE_WINDOW_S = 60
LEADERBOARD_CACHE_TTL_S = 1.0
MAX_LEADERBOARD_CACHE_ENTRIES = 64
MAX_STREAK_CACHE_ENTRIES = 512


@dataclass(frozen=True, slots=True)
class _CachedLeaderboard:
    created_at: float
    cycle_id: int
    last_seq: int
    as_of: str
    entries: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _CachedStreak:
    settled_count: int
    current: int
    longest: int


class PredictionExistsError(AppError):
    status_code = 409
    code = "PREDICTION_EXISTS"

    def __init__(self, prediction: dict[str, Any]) -> None:
        super().__init__(
            f"You have already predicted over {prediction['over']} of innings "
            f"{prediction['innings']}.",
            code="PREDICTION_EXISTS",
            status_code=409,
        )
        self.prediction = prediction


def serialize_prediction(row: PredictionRow, match_id: str) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "matchId": match_id,
        "cycle": row.cycle_no,
        "innings": row.innings,
        "over": row.over_no,
        "bucket": row.bucket,
        "status": row.status,
        "createdAt": iso(row.created_at),
    }
    if row.status == "settled":
        data.update(
            {
                "truncated": row.truncated,
                "actualRuns": row.actual_runs,
                "actualBucket": row.actual_bucket,
                "points": row.points,
                "settledAt": iso(row.settled_at) if row.settled_at else None,
            }
        )
    elif row.status == "void":
        data.update(
            {
                "voidReason": row.void_reason,
                "settledAt": iso(row.settled_at) if row.settled_at else None,
            }
        )
    return data


def _serialize_leaderboard_row(row: LeaderboardRow) -> dict[str, Any]:
    adjacent, incorrect = derive_outcome_counts(
        points=row.points, settled=row.settled, exact=row.exact
    )
    return {
        "rank": row.rank,
        "userId": str(row.user_id),
        "name": row.name,
        "points": row.points,
        "settled": row.settled,
        "exact": row.exact,
        "adjacent": adjacent,
        "incorrect": incorrect,
        "accuracy": compute_accuracy(row.exact, row.settled),
    }


async def settle_on_delivery(context: DeliveryContext) -> None:
    """Delivery hook: settle completed/truncated overs and void unplayed overs atomically.

    Runs inside `LiveService.tick()`'s transaction before commit — never commits on its own.
    Control frames are written to `outbox_events` and appended to `context.outbox` so
    `LiveRuntime.publish_tick()` broadcasts them only after the commit succeeds.
    """
    if context.over_completed:
        assert context.over_runs is not None
        actual_bucket = classify_bucket(context.over_runs)
        truncated = context.over_complete is False
        outcome = await predictions_db.settle_over(
            context.tx,
            cycle_id=context.cycle_id,
            innings=context.innings,
            over_no=context.over_no,
            actual_runs=context.over_runs,
            actual_bucket=actual_bucket,
            truncated=truncated,
        )
        settled_frame = control_frame(
            "over_settled",
            matchId=live.PUBLIC_ID,
            cycle=context.cycle_no,
            innings=context.innings,
            over=context.over_no,
            runs=context.over_runs,
            bucket=actual_bucket,
            truncated=truncated,
            ballSeq=context.seq,
        )
        oid = await live.insert_outbox(context.tx, "over_settled", settled_frame)
        context.outbox.append((oid, settled_frame))

        if outcome.settled_count > 0:
            lb_frame = control_frame(
                "leaderboard_updated",
                matchId=live.PUBLIC_ID,
                scope="all",
                cycle=context.cycle_no,
                asOf=iso(datetime.now(UTC)),
                ballSeq=context.seq,
            )
            lb_oid = await live.insert_outbox(context.tx, "leaderboard_updated", lb_frame)
            context.outbox.append((lb_oid, lb_frame))

    if context.innings_ended:
        # Void only unplayed future overs of the completed innings; preserve innings-2 picks.
        await predictions_db.void_unplayed_after_innings_end(
            context.tx,
            cycle_id=context.cycle_id,
            innings=context.innings,
            after_over_no=context.over_no,
        )


async def void_on_abandon(context: AbandonContext) -> None:
    """Abandon hook: void every pending prediction of the abandoned cycle atomically."""
    await predictions_db.void_pending_for_cycle(
        context.tx, cycle_id=context.cycle_id, reason="cycle_abandoned"
    )


class PredictionService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        limiter: RateLimiter,
        *,
        lb_cache_max: int = MAX_LEADERBOARD_CACHE_ENTRIES,
        streak_cache_max: int = MAX_STREAK_CACHE_ENTRIES,
        lb_cache_ttl_s: float = LEADERBOARD_CACHE_TTL_S,
    ) -> None:
        self._sessions = sessions
        self._limiter = limiter
        self._lb_cache_max = lb_cache_max
        self._streak_cache_max = streak_cache_max
        self._lb_cache_ttl_s = lb_cache_ttl_s
        # Keyed strictly by (scope, limit) with cycle_id/last_seq stored inside the value so
        # advancing sequence numbers never grow the cache unboundedly.
        self._lb_cache: OrderedDict[tuple[str, int], _CachedLeaderboard] = OrderedDict()
        # Bounded per-user streak cache invalidated automatically when settled count changes.
        self._streak_cache: OrderedDict[uuid.UUID, _CachedStreak] = OrderedDict()

    def _evict_expired_lb(self, now_mono: float) -> None:
        expired = [
            key
            for key, entry in self._lb_cache.items()
            if now_mono - entry.created_at >= self._lb_cache_ttl_s
        ]
        for key in expired:
            self._lb_cache.pop(key, None)

    def _get_cached_lb(
        self, *, scope: str, limit: int, cycle_id: int, last_seq: int, now_mono: float
    ) -> _CachedLeaderboard | None:
        self._evict_expired_lb(now_mono)
        key = (scope, limit)
        entry = self._lb_cache.get(key)
        if entry is None:
            return None
        if entry.cycle_id != cycle_id or entry.last_seq != last_seq:
            self._lb_cache.pop(key, None)
            return None
        self._lb_cache.move_to_end(key)
        return entry

    def _store_cached_lb(self, *, scope: str, limit: int, entry: _CachedLeaderboard) -> None:
        key = (scope, limit)
        self._lb_cache[key] = entry
        self._lb_cache.move_to_end(key)
        while len(self._lb_cache) > self._lb_cache_max:
            self._lb_cache.popitem(last=False)

    async def _user_streaks(
        self, session: AsyncSession, *, user_id: uuid.UUID, settled_count: int
    ) -> tuple[int, int]:
        cached = self._streak_cache.get(user_id)
        if cached is not None and cached.settled_count == settled_count:
            self._streak_cache.move_to_end(user_id)
            return cached.current, cached.longest
        outcomes = await predictions_db.get_user_chronological_outcomes(session, user_id=user_id)
        current_streak, longest_streak = compute_streaks(outcomes)
        self._streak_cache[user_id] = _CachedStreak(
            settled_count=settled_count, current=current_streak, longest=longest_streak
        )
        self._streak_cache.move_to_end(user_id)
        while len(self._streak_cache) > self._streak_cache_max:
            self._streak_cache.popitem(last=False)
        return current_streak, longest_streak

    async def submit(
        self,
        *,
        match_id: str,
        user_id: uuid.UUID,
        innings: int,
        over_no: int,
        bucket: str,
        expected_cycle: int | None = None,
    ) -> dict[str, Any]:
        """Submit a prediction under a shared stream lock (`FOR SHARE`).

        Because `tick()` and `new_match()` take `FOR UPDATE` on the same `match_streams` row,
        a prediction and the first delivery of its over are strictly serialized: either the
        prediction commits first (and is eligible for settlement), or it sees the updated
        gate and is rejected with 409 `PREDICTION_CLOSED`.
        """
        if match_id != live.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)

        await self._limiter.hit_all(
            [(f"prediction:{user_id}", PREDICTION_RATE_LIMIT)],
            window_s=PREDICTION_RATE_WINDOW_S,
            message="Too many prediction attempts; please wait a moment",
        )

        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            stream = await live.lock_stream_shared(session)
            if stream.cycle_id is None:
                raise AppError(
                    "The live match is starting; try again shortly",
                    code="SERVICE_UNAVAILABLE",
                    status_code=503,
                    headers={"Retry-After": "2"},
                )
            cycle = await live.get_cycle(session, stream.cycle_id)
            if expected_cycle is not None and cycle.cycle_no != expected_cycle:
                raise AppError(
                    f"Match cycle {expected_cycle} is no longer active.",
                    code="PREDICTION_CLOSED",
                    status_code=409,
                )
            if not is_over_open(
                gate_innings=stream.innings,
                gate_next_over=stream.next_over_no,
                target_innings=innings,
                target_over=over_no,
            ):
                raise AppError(
                    f"Predictions for innings {innings}, over {over_no} are closed.",
                    code="PREDICTION_CLOSED",
                    status_code=409,
                )
            inserted = await predictions_db.insert_prediction(
                session,
                user_id=user_id,
                cycle_id=stream.cycle_id,
                cycle_no=cycle.cycle_no,
                innings=innings,
                over_no=over_no,
                bucket=bucket,
            )
            if inserted is None:
                existing = await predictions_db.get_prediction_for_user_over(
                    session,
                    user_id=user_id,
                    cycle_id=stream.cycle_id,
                    innings=innings,
                    over_no=over_no,
                )
                assert existing is not None
                raise PredictionExistsError(serialize_prediction(existing, stream.public_id))
            return serialize_prediction(inserted, stream.public_id)

    async def reconcile_pending(self, *, limit: int = 50) -> list[tuple[int, str]]:
        """Idempotently settle/void overdue pending predictions from committed deliveries.

        Returns outbox `(id, frame)` pairs only for overs that actually transitioned rows.
        """
        async with self._sessions() as session:
            groups = await predictions_db.find_overdue_pending_groups(session, limit=limit)
        if not groups:
            return []

        outbox: list[tuple[int, str]] = []
        any_settled = False
        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            for g in groups:
                if g.kind == "void_abandoned":
                    await predictions_db.void_pending_for_cycle(
                        session, cycle_id=g.cycle_id, reason="cycle_abandoned"
                    )
                elif g.kind == "void_innings":
                    await predictions_db.void_unplayed_after_innings_end(
                        session,
                        cycle_id=g.cycle_id,
                        innings=g.innings,
                        after_over_no=g.over_no - 1,
                    )
                elif g.kind == "settle" and g.actual_runs is not None:
                    actual_bucket = classify_bucket(g.actual_runs)
                    outcome = await predictions_db.settle_over(
                        session,
                        cycle_id=g.cycle_id,
                        innings=g.innings,
                        over_no=g.over_no,
                        actual_runs=g.actual_runs,
                        actual_bucket=actual_bucket,
                        truncated=g.truncated,
                    )
                    if outcome.settled_count > 0:
                        any_settled = True
                        settled_frame = control_frame(
                            "over_settled",
                            matchId=live.PUBLIC_ID,
                            cycle=g.cycle_no,
                            innings=g.innings,
                            over=g.over_no,
                            runs=g.actual_runs,
                            bucket=actual_bucket,
                            truncated=g.truncated,
                            ballSeq=g.ball_seq,
                        )
                        oid = await live.insert_outbox(session, "over_settled", settled_frame)
                        outbox.append((oid, settled_frame))
            if any_settled:
                lb_frame = control_frame(
                    "leaderboard_updated",
                    matchId=live.PUBLIC_ID,
                    scope="all",
                    cycle=groups[-1].cycle_no,
                    asOf=iso(datetime.now(UTC)),
                    ballSeq=groups[-1].ball_seq,
                )
                lb_oid = await live.insert_outbox(session, "leaderboard_updated", lb_frame)
                outbox.append((lb_oid, lb_frame))
        if any_settled:
            self.invalidate_cache()
        return outbox

    async def leaderboard(
        self,
        *,
        match_id: str,
        scope: str,
        limit: int,
        viewer_id: uuid.UUID | None,
    ) -> dict[str, Any]:
        """Public leaderboard (`scope='all'` lifetime or `scope='cycle'` current cycle)."""
        if match_id != live.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        if scope not in ("all", "cycle"):
            raise AppError(
                "scope must be 'all' or 'cycle'", code="VALIDATION_ERROR", status_code=400
            )

        async with self._sessions() as session:
            stream = await live.read_stream(session)
            if stream is None or stream.cycle_id is None:
                raise AppError(
                    "The live match is starting; try again shortly",
                    code="SERVICE_UNAVAILABLE",
                    status_code=503,
                    headers={"Retry-After": "2"},
                )
            cycle = await live.get_cycle(session, stream.cycle_id)
            now_mono = time.monotonic()
            cached = self._get_cached_lb(
                scope=scope,
                limit=limit,
                cycle_id=stream.cycle_id,
                last_seq=stream.last_seq,
                now_mono=now_mono,
            )
            if cached is not None:
                as_of, entries_json = cached.as_of, cached.entries
                me_row: LeaderboardRow | None = None
                if viewer_id is not None:
                    if scope == "all":
                        _, me_row = await predictions_db.get_leaderboard_all(
                            session, limit=0, viewer_id=viewer_id
                        )
                    else:
                        _, me_row = await predictions_db.get_leaderboard_cycle(
                            session, cycle_id=stream.cycle_id, limit=0, viewer_id=viewer_id
                        )
            else:
                if scope == "all":
                    rows, me_row = await predictions_db.get_leaderboard_all(
                        session, limit=limit, viewer_id=viewer_id
                    )
                else:
                    rows, me_row = await predictions_db.get_leaderboard_cycle(
                        session, cycle_id=stream.cycle_id, limit=limit, viewer_id=viewer_id
                    )
                as_of = iso(stream.db_now)
                entries_json = [_serialize_leaderboard_row(r) for r in rows]
                self._store_cached_lb(
                    scope=scope,
                    limit=limit,
                    entry=_CachedLeaderboard(
                        created_at=now_mono,
                        cycle_id=stream.cycle_id,
                        last_seq=stream.last_seq,
                        as_of=as_of,
                        entries=entries_json,
                    ),
                )

            me_payload: dict[str, Any] | None = None
            if me_row is not None:
                me_payload = _serialize_leaderboard_row(me_row)
                if scope == "all" and viewer_id is not None:
                    current_streak, longest_streak = await self._user_streaks(
                        session, user_id=viewer_id, settled_count=me_row.settled
                    )
                    me_payload["currentStreak"] = current_streak
                    me_payload["longestStreak"] = longest_streak

        result: dict[str, Any] = {
            "leaderboard": entries_json,
            "scope": scope,
            "cycle": cycle.cycle_no,
            "asOf": as_of,
            "tiePolicy": "shared_rank_competition",
        }
        if viewer_id is not None:
            result["me"] = me_payload
        return result

    async def my_history(
        self,
        *,
        match_id: str,
        user_id: uuid.UUID,
        scope: str,
        cycle_no: int | None,
        limit: int,
    ) -> dict[str, Any]:
        """Authenticated user's own prediction history and lifetime statistics."""
        if match_id != live.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        if scope not in ("recent", "current", "pending", "settled", "void", "all"):
            raise AppError(
                "scope must be one of recent, current, pending, settled, void, all",
                code="VALIDATION_ERROR",
                status_code=400,
            )

        async with self._sessions() as session:
            stream = await live.read_stream(session)
            if stream is None or stream.cycle_id is None:
                raise AppError(
                    "The live match is starting; try again shortly",
                    code="SERVICE_UNAVAILABLE",
                    status_code=503,
                    headers={"Retry-After": "2"},
                )
            rows = await predictions_db.list_user_predictions(
                session,
                user_id=user_id,
                current_cycle_id=stream.cycle_id,
                scope=scope,
                cycle_no=cycle_no,
                limit=limit,
            )
            counts = await predictions_db.get_user_summary_counts(session, user_id=user_id)
            current_streak, longest_streak = await self._user_streaks(
                session, user_id=user_id, settled_count=counts["settled"]
            )
            _, me_row = await predictions_db.get_leaderboard_all(
                session, limit=0, viewer_id=user_id
            )

        return {
            "predictions": [serialize_prediction(r, match_id) for r in rows],
            "stats": {
                **counts,
                "accuracy": compute_accuracy(counts["exact"], counts["settled"]),
                "currentStreak": current_streak,
                "longestStreak": longest_streak,
                "rank": me_row.rank if me_row is not None else None,
            },
        }

    def invalidate_cache(self) -> None:
        self._lb_cache.clear()
        self._streak_cache.clear()

    async def verify_totals(self) -> list[dict[str, Any]]:
        async with self._sessions() as session:
            return await predictions_db.verify_leaderboard_totals(session)
