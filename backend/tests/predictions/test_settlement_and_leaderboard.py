"""Phase 07B: settlement, truncated/void handling, leaderboards, history, stats & benchmark."""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from krikbuzz.app.live.codec import encode_state
from krikbuzz.app.live.payload import ball_payload, compact
from krikbuzz.app.live.service import DeliveryContext
from krikbuzz.app.predictions.service import PredictionService, settle_on_delivery
from krikbuzz.domain.cricket.bowling import legal_bowler_choices
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome, DismissalKind, Wicket
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.domain.cricket.state import MatchState
from krikbuzz.infra.db import live
from krikbuzz.infra.db import predictions as predictions_db
from tests.auth.helpers import bearer, signup
from tests.live.server import Server, admin_headers, collect, running_server

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def server(live_engine: AsyncEngine, live_database: str) -> AsyncIterator[Server]:
    async with running_server(live_database) as s:
        yield s


def _sessions(server: Server) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = server.app.state.session_factory
    return factory


def _preds(server: Server) -> PredictionService:
    svc: PredictionService = server.app.state.predictions
    return svc


async def _user(server: Server, email: str, name: str = "Fan") -> tuple[dict[str, str], uuid.UUID]:
    response = await signup(server.http, email=email, name=name)
    assert response.status_code == 201, response.text
    body = response.json()
    return bearer(body["token"]), uuid.UUID(body["user"]["id"])


async def _submit(
    server: Server, headers: dict[str, str], innings: int, over: int, bucket: str
) -> None:
    r = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": innings, "over": over, "bucket": bucket},
        headers=headers,
    )
    assert r.status_code == 201, r.text


async def _play_over(server: Server, outcomes: list[DeliveryOutcome]) -> int:
    """Apply explicit outcomes directly through the authoritative tick path + settle hook."""
    # Drive real cricket state for deterministic outcomes (including extras / wickets / chases).
    async with _sessions(server)() as session, session.begin():
        stream = await live.lock_stream(session)
        assert stream.cycle_id is not None
        cycle = await live.get_cycle(session, stream.cycle_id)
        from krikbuzz.app.live.codec import decode_state

        setup = make_cycle_setup(cycle.cycle_no, stream.root_seed)
        state = decode_state(cycle.state, setup)
        seq = stream.last_seq
        for outcome in outcomes:
            if state.needs_bowler:
                state = assign_bowler(state, legal_bowler_choices(state)[0])
            step = apply_delivery(state, outcome)
            state = step.state
            delivery = step.delivery
            assert delivery is not None
            seq += 1
            await live.insert_ball(
                session,
                {
                    "stream_id": 1,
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
                    "ends_cycle": state.status.value == "completed",
                    "created_at": stream.db_now,
                },
                compact(
                    ball_payload(
                        public_id=stream.public_id,
                        seq=seq,
                        cycle_no=cycle.cycle_no,
                        delivery=delivery,
                        state=state,
                        timestamp=stream.db_now,
                    )
                ),
            )
            from krikbuzz.domain.cricket.events import InningsCompleted, OverCompleted

            over_ev = next((e for e in step.events if isinstance(e, OverCompleted)), None)
            inn_ev = next((e for e in step.events if isinstance(e, InningsCompleted)), None)
            ctx = DeliveryContext(
                tx=session,
                seq=seq,
                cycle_id=stream.cycle_id,
                cycle_no=cycle.cycle_no,
                innings=delivery.innings,
                over_no=delivery.over_no,
                ball_in_over=delivery.ball_in_over,
                over_completed=over_ev is not None,
                over_runs=over_ev.runs if over_ev is not None else None,
                over_complete=over_ev.complete if over_ev is not None else None,
                innings_ended=delivery.innings_end is not None,
                innings_completed=inn_ev.innings if inn_ev is not None else None,
                cycle_completed=state.status.value == "completed",
                payload={},
                mode="manual",
                outbox=[],
            )
            await settle_on_delivery(ctx)
        await live.save_cycle_state(session, stream.cycle_id, encode_state(state))
        from krikbuzz.app.live.service import prediction_gate

        gi, go = prediction_gate(state)
        await live.update_stream(
            session,
            last_seq=seq,
            cycle_id=stream.cycle_id,
            last_ball_at=stream.db_now,
            innings=gi,
            next_over_no=go,
        )
    server.runtime.service._cache = None
    server.runtime._snap = None
    return seq


def _build_all_out_state(overs_completed: int = 0) -> MatchState:
    setup = make_cycle_setup(1, 2026)
    state = start_match(setup).state
    for _ in range(overs_completed):
        state = assign_bowler(state, legal_bowler_choices(state)[0])
        for _b in range(6):
            state = apply_delivery(state, DeliveryOutcome.hit(1)).state
    # Fall 9 wickets so the next ball ends the innings mid-over.
    state = assign_bowler(state, legal_bowler_choices(state)[0])
    for _w in range(9):
        if state.needs_bowler:
            state = assign_bowler(state, legal_bowler_choices(state)[0])
        state = apply_delivery(
            state, DeliveryOutcome.dot().with_wicket(Wicket(DismissalKind.BOWLED))
        ).state
    return state


# --------------------------------------------------------------- settlement & extras


async def test_automatic_settlement_with_extras_and_multiple_users(server: Server) -> None:
    u1, _ = await _user(server, "a@example.com", "Asha")
    u2, _ = await _user(server, "b@example.com", "Bharat")
    u3, _ = await _user(server, "c@example.com", "Chitra")

    await _submit(server, u1, 1, 1, "11+")  # exact
    await _submit(server, u2, 1, 1, "6-10")  # adjacent
    await _submit(server, u3, 1, 1, "0-5")  # opposite

    # 1 wide (1) + 1 no-ball with 2 bat runs (3) + 6 legal balls totaling 8 runs -> total 12 (11+)
    await _play_over(
        server,
        [
            DeliveryOutcome.wide(0),
            DeliveryOutcome.no_ball(2),
            DeliveryOutcome.hit(4),
            DeliveryOutcome.bye(1),
            DeliveryOutcome.dot(),
            DeliveryOutcome.hit(1),
            DeliveryOutcome.hit(2),
            DeliveryOutcome.dot(),
        ],
    )

    lb = (await server.http.get("/api/matches/demo/leaderboard")).json()
    assert lb["scope"] == "all"
    assert lb["tiePolicy"] == "shared_rank_competition"
    rows = {r["name"]: r for r in lb["leaderboard"]}
    assert rows["Asha"]["points"] == 10 and rows["Asha"]["rank"] == 1
    assert rows["Asha"]["exact"] == 1 and rows["Asha"]["adjacent"] == 0
    assert rows["Bharat"]["points"] == 3 and rows["Bharat"]["rank"] == 2
    assert rows["Bharat"]["adjacent"] == 1
    assert rows["Chitra"]["points"] == 0 and rows["Chitra"]["rank"] == 3
    assert rows["Chitra"]["incorrect"] == 1
    # Never leak sensitive fields
    raw = json.dumps(lb).lower()
    assert "email" not in raw and "@example.com" not in raw and "password" not in raw
    assert await _preds(server).verify_totals() == []


async def test_truncated_over_and_unplayed_voids_preserve_innings_two(server: Server) -> None:
    u1, _ = await _user(server, "t1@example.com", "Tara")
    # Pick over 2 (will be truncated), over 4 (unplayed, voided), and innings 2 over 1 (preserved!)
    await _submit(server, u1, 1, 2, "0-5")
    await _submit(server, u1, 1, 4, "6-10")
    await _submit(server, u1, 2, 1, "6-10")

    # Over 1: 6 wickets (all 0 runs), over 2: 3 wickets then 4th ball = 10th wicket (truncated at 0)
    outcomes = [
        *[DeliveryOutcome.dot().with_wicket(Wicket(DismissalKind.BOWLED)) for _ in range(6)],
        *[DeliveryOutcome.dot().with_wicket(Wicket(DismissalKind.BOWLED)) for _ in range(4)],
    ]
    await _play_over(server, outcomes)

    hist = (await server.http.get("/api/matches/demo/predictions/me?scope=all", headers=u1)).json()
    by_key = {(p["innings"], p["over"]): p for p in hist["predictions"]}
    assert by_key[(1, 2)]["status"] == "settled"
    assert by_key[(1, 2)]["truncated"] is True
    assert by_key[(1, 2)]["points"] == 10
    assert by_key[(1, 4)]["status"] == "void"
    assert by_key[(1, 4)]["voidReason"] == "innings_ended"
    # Innings 2 over 1 MUST stay pending!
    assert by_key[(2, 1)]["status"] == "pending"
    # Void excluded from accuracy
    assert hist["stats"]["settled"] == 1
    assert hist["stats"]["void"] == 1
    assert hist["stats"]["pending"] == 1
    assert hist["stats"]["accuracy"] == 100.0


async def test_chase_ending_on_wide_truncates_and_settles(server: Server) -> None:
    u1, _ = await _user(server, "ch@example.com", "Chetan")
    await _submit(server, u1, 2, 1, "0-5")
    await _submit(server, u1, 2, 2, "6-10")
    # All-out innings 1 for 0 runs (target = 1)
    await _play_over(
        server,
        [DeliveryOutcome.dot().with_wicket(Wicket(DismissalKind.BOWLED)) for _ in range(10)],
    )
    # Innings 2 won immediately by a wide (1 run total -> bucket 0-5, truncated=True)
    await _play_over(server, [DeliveryOutcome.wide(0)])

    hist = (await server.http.get("/api/matches/demo/predictions/me?scope=all", headers=u1)).json()
    by_key = {(p["innings"], p["over"]): p for p in hist["predictions"]}
    assert by_key[(2, 1)]["status"] == "settled"
    assert by_key[(2, 1)]["truncated"] is True
    assert by_key[(2, 1)]["actualRuns"] == 1
    assert by_key[(2, 1)]["points"] == 10
    assert by_key[(2, 2)]["status"] == "void"
    assert by_key[(2, 2)]["voidReason"] == "innings_ended"


async def test_current_cycle_vs_lifetime_leaderboard_and_abandon_preserves_settled(
    server: Server, live_engine: AsyncEngine
) -> None:
    u1, _ = await _user(server, "life@example.com", "Leela")
    admin = await admin_headers(server, live_engine)
    await _submit(server, u1, 1, 1, "6-10")
    await _submit(server, u1, 1, 3, "11+")
    await _play_over(server, [DeliveryOutcome.hit(1) for _ in range(6)])  # 6 runs -> exact (10 pts)

    # Abandon cycle 1 (voids pending over 3, preserves settled over 1!)
    r = await server.http.post(
        "/api/matches/demo/simulate", json={"action": "new_match"}, headers=admin
    )
    assert r.status_code == 200

    # Cycle 2 leaderboard MUST be empty (cycle 1 must not contaminate it)
    cycle_lb = (await server.http.get("/api/matches/demo/leaderboard?scope=cycle")).json()
    assert cycle_lb["cycle"] == 2
    assert cycle_lb["leaderboard"] == []

    # Lifetime leaderboard STILL shows cycle 1 points
    all_lb = (await server.http.get("/api/matches/demo/leaderboard?scope=all")).json()
    assert len(all_lb["leaderboard"]) == 1
    assert all_lb["leaderboard"][0]["points"] == 10


# --------------------------------------------------------------- idempotency & rollback


async def test_double_and_concurrent_settlement_award_points_once(server: Server) -> None:
    u1, _ = await _user(server, "idem@example.com", "Isha")
    await _submit(server, u1, 1, 1, "6-10")
    async with _sessions(server)() as session:
        cycle_id = int(
            await session.scalar(text("SELECT cycle_id FROM match_streams WHERE id = 1")) or 0
        )

    async def run_settle() -> int:
        async with _sessions(server)() as s, s.begin():
            res = await predictions_db.settle_over(
                s,
                cycle_id=cycle_id,
                innings=1,
                over_no=1,
                actual_runs=8,
                actual_bucket="6-10",
                truncated=False,
            )
            return res.settled_count

    counts = await asyncio.gather(*(run_settle() for _ in range(8)))
    assert sum(counts) == 1
    assert await run_settle() == 0
    assert await _preds(server).verify_totals() == []
    lb = (await server.http.get("/api/matches/demo/leaderboard")).json()
    assert lb["leaderboard"][0]["points"] == 10
    assert lb["leaderboard"][0]["settled"] == 1


async def test_rollback_during_settlement_leaves_no_partial_points(server: Server) -> None:
    u1, _ = await _user(server, "rb@example.com", "Rohan")
    await _submit(server, u1, 1, 1, "6-10")
    async with _sessions(server)() as session:
        cycle_id = int(
            await session.scalar(text("SELECT cycle_id FROM match_streams WHERE id = 1")) or 0
        )

    with pytest.raises(RuntimeError):
        async with _sessions(server)() as s, s.begin():
            await predictions_db.settle_over(
                s,
                cycle_id=cycle_id,
                innings=1,
                over_no=1,
                actual_runs=7,
                actual_bucket="6-10",
                truncated=False,
            )
            raise RuntimeError("boom")

    lb = (await server.http.get("/api/matches/demo/leaderboard")).json()
    assert lb["leaderboard"] == []
    assert await _preds(server).verify_totals() == []


async def test_reconcile_recovers_missed_settlement_and_is_idempotent(server: Server) -> None:
    u1, _ = await _user(server, "rec@example.com", "Reema")
    # Play over 1 directly WITHOUT settlement hook (simulating Phase 07A pending row)
    await _submit(server, u1, 1, 1, "6-10")
    async with _sessions(server)() as s, s.begin():
        # Manually insert 6 balls of 1 run each for over 1 (bypassing settlement)
        stream = await live.lock_stream(s)
        assert stream.cycle_id is not None
        setup = make_cycle_setup(1, stream.root_seed)
        state = assign_bowler(start_match(setup).state, setup.bowling_first.bowler_ids[0])
        for b in range(1, 7):
            step = apply_delivery(state, DeliveryOutcome.hit(1))
            state = step.state
            d = step.delivery
            assert d is not None
            await live.insert_ball(
                s,
                {
                    "stream_id": 1,
                    "seq": b,
                    "cycle_id": stream.cycle_id,
                    "innings": d.innings,
                    "over_no": d.over_no,
                    "ball_in_over": d.ball_in_over,
                    "legal_in_over": d.legal_in_over,
                    "legal_in_innings": d.legal_in_innings,
                    "is_legal": d.is_legal,
                    "batting_team_id": d.batting_team_id,
                    "batter_id": d.striker_id,
                    "non_striker_id": d.non_striker_id,
                    "bowler_id": d.bowler_id,
                    "runs_bat": d.outcome.bat_runs,
                    "extra_type": d.outcome.extra.value,
                    "extra_runs": d.outcome.extra_runs,
                    "total_runs": d.total_runs,
                    "boundary": d.outcome.boundary,
                    "is_free_hit": d.is_free_hit,
                    "wicket_kind": None,
                    "player_out_id": None,
                    "score_runs": d.runs_after,
                    "score_wickets": d.wickets_after,
                    "innings_end": None,
                    "ends_cycle": False,
                    "created_at": stream.db_now,
                },
                compact(
                    ball_payload(
                        public_id=stream.public_id,
                        seq=b,
                        cycle_no=1,
                        delivery=d,
                        state=state,
                        timestamp=stream.db_now,
                    )
                ),
            )

    first_outbox = await _preds(server).reconcile_pending()
    assert len(first_outbox) == 2  # over_settled + leaderboard_updated
    second_outbox = await _preds(server).reconcile_pending()
    assert second_outbox == []  # zero duplicate notifications!
    assert await _preds(server).verify_totals() == []
    lb = (await server.http.get("/api/matches/demo/leaderboard")).json()
    assert lb["leaderboard"][0]["points"] == 10


async def test_verify_totals_detects_drift_without_modifying(server: Server) -> None:
    u1, uid = await _user(server, "drift@example.com", "Dev")
    await _submit(server, u1, 1, 1, "6-10")
    await _play_over(server, [DeliveryOutcome.hit(1) for _ in range(6)])
    async with _sessions(server)() as s, s.begin():
        await s.execute(
            text("UPDATE leaderboard_totals SET points = 99 WHERE user_id = :u"), {"u": uid}
        )
    diffs = await _preds(server).verify_totals()
    assert len(diffs) == 1
    assert diffs[0]["expectedPoints"] == 10 and diffs[0]["actualPoints"] == 99


# --------------------------------------------------------------- leaderboard, auth & streaks


async def test_leaderboard_ties_limit_and_viewer_outside_limit(server: Server) -> None:
    # Create 4 users; submit out-of-order advance predictions to verify chronology streaks!
    u1, _ = await _user(server, "u1@example.com", "Alpha")
    u2, _ = await _user(server, "u2@example.com", "Beta")
    u3, _ = await _user(server, "u3@example.com", "Gamma")
    u4, _ = await _user(server, "u4@example.com", "Delta")

    # Over 1 & 2 score 4 runs each (bucket 0-5) so 0-5=10, 6-10=3 (adj), 11+=0 (opposite).
    # Submit over 2 BEFORE over 1 to prove streaks follow cricket chronology, not submission order!
    await _submit(server, u1, 1, 2, "0-5")  # exact (over 2 = 4) -> streak = 2
    await _submit(server, u1, 1, 1, "0-5")  # exact (over 1 = 4) -> streak = 1
    await _submit(server, u2, 1, 1, "0-5")  # exact (10)
    await _submit(server, u2, 1, 2, "0-5")  # exact (10) -> tied with Alpha at 20!
    await _submit(server, u3, 1, 1, "6-10")  # adj (3) -> rank 3
    await _submit(server, u4, 1, 1, "11+")  # opp (0) -> rank 4 outside limit=2

    await _play_over(
        server, [DeliveryOutcome.hit(1) if i < 4 else DeliveryOutcome.dot() for i in range(6)]
    )
    await _play_over(
        server, [DeliveryOutcome.hit(1) if i < 4 else DeliveryOutcome.dot() for i in range(6)]
    )

    # Anonymous + invalid token both degrade to anonymous cleanly
    anon = await server.http.get("/api/matches/demo/leaderboard?limit=2")
    assert anon.status_code == 200 and "me" not in anon.json()
    bad_tok = await server.http.get(
        "/api/matches/demo/leaderboard?limit=2", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert bad_tok.status_code == 200 and "me" not in bad_tok.json()

    # Shared competition rank (1, 1, 3, 4) and viewer outside limit=2
    data = (await server.http.get("/api/matches/demo/leaderboard?limit=2", headers=u4)).json()
    assert [e["rank"] for e in data["leaderboard"]] == [1, 1]
    assert data["me"]["name"] == "Delta"
    assert data["me"]["rank"] == 4
    assert data["me"]["points"] == 0

    # Personal history security: 401 without token, isolated per user
    assert (await server.http.get("/api/matches/demo/predictions/me")).status_code == 401
    assert (
        await server.http.get(
            "/api/matches/demo/predictions/me", headers={"Authorization": "Bearer bad"}
        )
    ).status_code == 401

    h1 = (await server.http.get("/api/matches/demo/predictions/me", headers=u1)).json()
    assert h1["stats"]["currentStreak"] == 2
    assert h1["stats"]["longestStreak"] == 2
    assert h1["stats"]["rank"] == 1
    assert len(h1["predictions"]) == 2
    assert all(p["bucket"] == "0-5" for p in h1["predictions"])


# --------------------------------------------------------------- realtime outbox events


async def test_realtime_over_settled_and_leaderboard_updated_have_no_seq(server: Server) -> None:
    u1, _ = await _user(server, "ws@example.com", "Waseem")
    await _submit(server, u1, 1, 1, "6-10")
    async with server.connect("matchId=demo&since=0") as ws:
        await collect(ws, "replay_complete")
        # Trigger real ticks via LiveRuntime so post-commit publish_tick broadcasts control frames
        for _ in range(15):
            result = await server.runtime.manual_step(None)
            if any('"over_settled"' in f for _, f in result.outbox):
                break
        frames = await collect(ws, "leaderboard_updated", timeout=5)
    settled = next(f for f in frames if f["type"] == "over_settled")
    lb_ev = next(f for f in frames if f["type"] == "leaderboard_updated")
    assert "seq" not in settled and settled["ballSeq"] >= 6
    assert settled["matchId"] == "demo" and settled["cycle"] == 1
    assert "seq" not in lb_ev and lb_ev["matchId"] == "demo" and lb_ev["scope"] == "all"


# --------------------------------------------------------------- benchmark


@pytest.mark.parametrize("user_count", [1, 20, 50, 100])
async def test_settlement_benchmark(server: Server, user_count: int) -> None:
    # Seed users & predictions directly for fast, isolated measurement (no 100x Argon2 wait).
    async with _sessions(server)() as session, session.begin():
        cycle_id = int(
            await session.scalar(text("SELECT cycle_id FROM match_streams WHERE id = 1")) or 0
        )
        uids = [uuid.uuid4() for _ in range(user_count)]
        await session.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash) "
                "SELECT u, u::text || '@bench.test', 'Fan ' || row_number() OVER (), 'h' "
                "FROM unnest(CAST(:uids AS uuid[])) AS u"
            ),
            {"uids": uids},
        )
        buckets = ["0-5", "6-10", "11+"]
        await session.execute(
            text(
                "INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, bucket) "
                "SELECT 1, u, :cid, 1, 1, b "
                "FROM unnest(CAST(:uids AS uuid[]), CAST(:buckets AS text[])) AS t(u, b)"
            ),
            {
                "uids": uids,
                "buckets": [buckets[i % 3] for i in range(user_count)],
                "cid": cycle_id,
            },
        )

    t0 = time.perf_counter()
    async with _sessions(server)() as session, session.begin():
        outcome = await predictions_db.settle_over(
            session,
            cycle_id=cycle_id,
            innings=1,
            over_no=1,
            actual_runs=8,
            actual_bucket="6-10",
            truncated=False,
        )
    settle_ms = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    lb = await _preds(server).leaderboard(
        match_id="demo", scope="all", limit=50, viewer_id=uids[-1]
    )
    lb_ms = (time.perf_counter() - t1) * 1000

    assert outcome.settled_count == user_count
    assert len(lb["leaderboard"]) == min(50, user_count)
    assert lb["me"] is not None
    assert await _preds(server).verify_totals() == []
    print(f"[BENCH] users={user_count} settle={settle_ms:.2f}ms leaderboard={lb_ms:.2f}ms")


# --------------------------------------------------------------- cache & streak scaling


async def test_leaderboard_cache_is_bounded_and_isolates_viewers(server: Server) -> None:
    u1, _ = await _user(server, "cache1@example.com", "One")
    u2, _ = await _user(server, "cache2@example.com", "Two")
    await _submit(server, u1, 1, 1, "6-10")
    await _submit(server, u2, 1, 1, "0-5")
    await _play_over(server, [DeliveryOutcome.hit(1) for _ in range(6)])

    svc = PredictionService(_sessions(server), server.app.state.limiter, lb_cache_max=4)
    # Simulate thousands of advancing sequence numbers across multiple limits
    from krikbuzz.app.predictions.service import _CachedLeaderboard

    now = time.monotonic()
    for seq in range(2000):
        svc._store_cached_lb(
            scope="all",
            limit=10 + (seq % 10),
            entry=_CachedLeaderboard(
                created_at=now, cycle_id=1, last_seq=seq, as_of="t", entries=[]
            ),
        )
    assert len(svc._lb_cache) <= 4

    # Expired entries are evicted on lookup
    svc._lb_cache_ttl_s = 0.01
    await asyncio.sleep(0.02)
    assert (
        svc._get_cached_lb(
            scope="all", limit=10, cycle_id=1, last_seq=1999, now_mono=time.monotonic()
        )
        is None
    )
    assert len(svc._lb_cache) == 0

    # Authenticated responses carry private, no-store + Vary: Authorization; never leak `me`
    # (CORSMiddleware may append `Origin` to the Vary header.)
    r_anon = await server.http.get("/api/matches/demo/leaderboard")
    assert "authorization" in r_anon.headers["vary"].lower()
    assert "no-store" in r_anon.headers["cache-control"]
    assert "me" not in r_anon.json()

    r_u1 = await server.http.get("/api/matches/demo/leaderboard", headers=u1)
    assert r_u1.headers["cache-control"] == "private, no-store"
    assert "authorization" in r_u1.headers["vary"].lower()
    assert r_u1.json()["me"]["name"] == "One"

    r_u2 = await server.http.get("/api/matches/demo/leaderboard", headers=u2)
    assert r_u2.json()["me"]["name"] == "Two"


async def test_streak_cache_handles_large_history_and_invalidates_on_settlement(
    server: Server,
) -> None:
    _, uid = await _user(server, "big@example.com", "LongRunner")
    # Seed 10 completed historical cycles x 20 overs = 200 settled predictions directly
    # without disturbing the single live cycle enforced by uq_match_cycles_one_live.
    async with _sessions(server)() as session, session.begin():
        setup = make_cycle_setup(1, 2026)
        encoded = compact(encode_state(start_match(setup).state))
        cycle_ids: list[int] = []
        for cno in range(2, 12):
            cid = await session.scalar(
                text(
                    "INSERT INTO match_cycles (stream_id, cycle_no, team_a_id, team_b_id, "
                    "toss_winner_id, toss_decision, batting_first_id, seed, first_seq, last_seq, "
                    "status, state, ended_at) VALUES (1, :cno, :ta, :tb, :tw, :td, :bf, :seed, "
                    ":fs, :ls, 'completed', CAST(:st AS json), clock_timestamp()) RETURNING id"
                ),
                {
                    "cno": cno,
                    "ta": setup.team_a.id,
                    "tb": setup.team_b.id,
                    "tw": setup.toss_winner_id,
                    "td": setup.toss_decision.value,
                    "bf": setup.batting_first.id,
                    "seed": setup.seed + cno,
                    "fs": cno * 100,
                    "ls": cno * 100,
                    "st": encoded,
                },
            )
            assert cid is not None
            cycle_ids.append(int(cid))
        for cid in cycle_ids:
            for over_no in range(1, 21):
                pts = 10 if over_no <= 15 else 3
                actual = "6-10" if pts == 10 else "0-5"
                await session.execute(
                    text(
                        "INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, "
                        "bucket, status, actual_runs, actual_bucket, points, settled_at) "
                        "VALUES (1, :u, :c, 1, :o, '6-10', 'settled', 6, :a, :p, clock_timestamp())"
                    ),
                    {"u": uid, "c": cid, "o": over_no, "a": actual, "p": pts},
                )

    svc = _preds(server)
    svc.invalidate_cache()
    t0 = time.perf_counter()
    async with _sessions(server)() as session:
        cold = await svc._user_streaks(session, user_id=uid, settled_count=200)
    cold_ms = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    async with _sessions(server)() as session:
        warm = await svc._user_streaks(session, user_id=uid, settled_count=200)
    warm_ms = (time.perf_counter() - t1) * 1000

    # Each cycle has 15 exact (10 pts) then 5 adjacent (3 pts) -> current=0, longest=15
    assert cold == (0, 15)
    assert warm == (0, 15)

    # Settling one more exact prediction invalidates the cache via settled_count change.
    async with _sessions(server)() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, "
                "bucket, status, actual_runs, actual_bucket, points, settled_at) "
                "VALUES (1, :u, :c, 2, 1, '6-10', 'settled', 8, '6-10', 10, clock_timestamp())"
            ),
            {"u": uid, "c": cycle_ids[-1]},
        )
    async with _sessions(server)() as session:
        after = await svc._user_streaks(session, user_id=uid, settled_count=201)
    assert after == (1, 15)
    print(f"[BENCH] streak_200_history cold={cold_ms:.2f}ms warm={warm_ms:.2f}ms")
