"""Prediction API, window locking, concurrency, abandon hooks and lease logging tests."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from krikbuzz.app.live.codec import encode_state
from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.app.live.service import DeliveryContext, Lease
from krikbuzz.domain.cricket.bowling import legal_bowler_choices
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.domain.cricket.state import MatchState
from krikbuzz.infra.db import live
from tests.auth.helpers import bearer, signup
from tests.conftest import make_settings
from tests.live.server import Server, admin_headers, running_server

pytestmark = pytest.mark.db


async def fan_headers(server: Server, email: str = "fan@example.com") -> dict[str, str]:
    response = await signup(server.http, email=email)
    assert response.status_code == 201, response.text
    return bearer(response.json()["token"])


def _sessions(server: Server) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = server.app.state.session_factory
    return factory


@pytest_asyncio.fixture
async def server(live_engine: AsyncEngine, live_database: str) -> AsyncIterator[Server]:
    async with running_server(live_database) as s:
        yield s


async def _set_cycle_state(server: Server, state: MatchState, *, seq: int = 1) -> None:
    gate_i, gate_o = _gate(state)
    async with _sessions(server)() as session, session.begin():
        stream = await live.lock_stream(session)
        assert stream.cycle_id is not None
        await live.save_cycle_state(session, stream.cycle_id, encode_state(state))
        await live.update_stream(
            session,
            last_seq=seq,
            cycle_id=stream.cycle_id,
            last_ball_at=stream.db_now,
            innings=gate_i,
            next_over_no=gate_o,
        )
    server.runtime.service._cache = None
    server.runtime._snap = None


def _gate(state: MatchState) -> tuple[int, int]:
    from krikbuzz.app.live.service import prediction_gate

    return prediction_gate(state)


def _state_at_over(over_no: int, *, innings: int = 1) -> MatchState:
    setup = make_cycle_setup(1, 2026)
    state = start_match(setup).state
    for _ in range(1 if innings == 1 else 2):
        target_overs = over_no - 1 if state.current_innings.number == innings else 20
        for _over in range(target_overs):
            if state.current_innings.number != innings and innings == 2 and _over >= 20:
                break
            if state.needs_bowler:
                bowler = state.setup.team(state.current_innings.bowling_team_id).bowler_ids[
                    _over % 5
                ]
                state = assign_bowler(state, bowler)
            for _ball in range(6):
                state = apply_delivery(state, DeliveryOutcome.hit(1)).state
                if state.current_innings.ended is not None or state.status.value == "completed":
                    break
            if state.current_innings.number == innings and state.current_innings.over_no == over_no:
                break
    return state


# ------------------------------------------------------------------ contract & validation


async def test_submit_valid_prediction_and_persist(server: Server) -> None:
    headers = await fan_headers(server, "p1@example.com")
    response = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "6-10"},
        headers=headers,
    )
    assert response.status_code == 201
    pred = response.json()["prediction"]
    assert pred["matchId"] == "demo"
    assert pred["cycle"] == 1
    assert pred["innings"] == 1
    assert pred["over"] == 5
    assert pred["bucket"] == "6-10"
    assert pred["status"] == "pending"
    assert "createdAt" in pred

    async with _sessions(server)() as session:
        count = await session.scalar(text("SELECT count(*) FROM predictions"))
    assert count == 1


async def test_submit_rejects_anonymous_and_unknown_match(server: Server) -> None:
    anon = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "6-10"},
    )
    assert anon.status_code == 401
    headers = await fan_headers(server, "p2@example.com")
    unknown = await server.http.post(
        "/api/matches/nope/predictions",
        json={"innings": 1, "over": 5, "bucket": "6-10"},
        headers=headers,
    )
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "MATCH_NOT_FOUND"


@pytest.mark.parametrize(
    "payload",
    [
        {"innings": 3, "over": 5, "bucket": "6-10"},
        {"innings": 0, "over": 5, "bucket": "6-10"},
        {"innings": True, "over": 5, "bucket": "6-10"},
        {"innings": "1", "over": 5, "bucket": "6-10"},
        {"innings": 1, "over": 0, "bucket": "6-10"},
        {"innings": 1, "over": 21, "bucket": "6-10"},
        {"innings": 1, "over": 5.5, "bucket": "6-10"},
        {"innings": 1, "over": 5, "bucket": "6\u201310"},
        {"innings": 1, "over": 5, "bucket": "11+ "},
        {"innings": 1, "over": 5, "bucket": "0-10"},
        {},
    ],
)
async def test_submit_rejects_invalid_inputs_with_400(
    server: Server, payload: dict[str, object]
) -> None:
    headers = await fan_headers(server, "val@example.com")
    response = await server.http.post(
        "/api/matches/demo/predictions", json=payload, headers=headers
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_duplicate_prediction_returns_409_with_existing(server: Server) -> None:
    headers = await fan_headers(server, "dup@example.com")
    first = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "0-5"},
        headers=headers,
    )
    assert first.status_code == 201
    second = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "11+"},
        headers=headers,
    )
    assert second.status_code == 409
    body = second.json()
    assert body["code"] == "PREDICTION_EXISTS"
    assert body["prediction"]["id"] == first.json()["prediction"]["id"]
    assert body["prediction"]["bucket"] == "0-5"


async def test_client_cannot_override_identity_or_settlement_fields(server: Server) -> None:
    fan1 = await fan_headers(server, "real@example.com")
    fan2_uid = str(uuid.uuid4())
    response = await server.http.post(
        "/api/matches/demo/predictions",
        json={
            "innings": 1,
            "over": 4,
            "bucket": "11+",
            "userId": fan2_uid,
            "role": "admin",
            "status": "settled",
            "points": 10,
        },
        headers=fan1,
    )
    assert response.status_code == 201
    pred = response.json()["prediction"]
    assert pred["status"] == "pending"
    async with _sessions(server)() as session:
        owner = await session.scalar(
            text("SELECT user_id FROM predictions WHERE id = :id"), {"id": pred["id"]}
        )
        real_id = await session.scalar(
            text("SELECT id FROM users WHERE email = 'real@example.com'")
        )
    assert owner == real_id


async def test_optional_cycle_guard_rejects_stale_cycle(server: Server) -> None:
    headers = await fan_headers(server, "cyc@example.com")
    stale = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "6-10", "cycle": 99},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "PREDICTION_CLOSED"
    ok = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 5, "bucket": "6-10", "cycle": 1},
        headers=headers,
    )
    assert ok.status_code == 201


# ------------------------------------------------------------------ locking & transitions


@pytest.mark.parametrize(
    "first_ball",
    [
        DeliveryOutcome.hit(1),
        DeliveryOutcome.wide(0),
        DeliveryOutcome.no_ball(0),
    ],
)
async def test_first_physical_delivery_attempt_locks_over(
    server: Server, first_ball: DeliveryOutcome
) -> None:
    headers = await fan_headers(server, "lock@example.com")
    state = _state_at_over(8)
    await _set_cycle_state(server, state, seq=42)

    snap_before = (await server.http.get("/api/matches/demo")).json()
    assert snap_before["predictionWindow"] == {"innings": 1, "nextOpenOver": 8}

    # Before ball 1 of over 8 -> eligible
    before = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 8, "bucket": "6-10"},
        headers=headers,
    )
    assert before.status_code == 201

    # Bowl first delivery attempt (legal, wide, or no-ball)
    bowler = legal_bowler_choices(state)[0]
    state = assign_bowler(state, bowler)
    state = apply_delivery(state, first_ball).state
    await _set_cycle_state(server, state, seq=43)

    snap_after = (await server.http.get("/api/matches/demo")).json()
    assert snap_after["predictionWindow"] == {"innings": 1, "nextOpenOver": 9}

    # Over 8 is now closed for a second fan
    headers2 = await fan_headers(server, "late@example.com")
    closed = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 8, "bucket": "6-10"},
        headers=headers2,
    )
    assert closed.status_code == 409 and closed.json()["code"] == "PREDICTION_CLOSED"

    # Over 9 is eligible
    ok_next = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 9, "bucket": "6-10"},
        headers=headers2,
    )
    assert ok_next.status_code == 201

    # Completing over 8 must NOT jump eligibility to over 10
    while state.current_innings.over_no == 8:
        state = apply_delivery(state, DeliveryOutcome.hit(0)).state
    await _set_cycle_state(server, state, seq=49)
    snap_done = (await server.http.get("/api/matches/demo")).json()
    assert snap_done["predictionWindow"] == {"innings": 1, "nextOpenOver": 9}


async def test_final_over_innings_transition_and_restart_preserve_window(
    live_engine: AsyncEngine, live_database: str
) -> None:
    async with running_server(live_database) as first:
        headers = await fan_headers(first, "fin@example.com")
        state = _state_at_over(20)
        await _set_cycle_state(first, state, seq=114)
        # Over 20 open before ball 1
        snap = (await first.http.get("/api/matches/demo")).json()
        assert snap["predictionWindow"] == {"innings": 1, "nextOpenOver": 20}
        # First ball of over 20 locks over 20 -> window moves to innings 2 over 1
        bowler = legal_bowler_choices(state)[0]
        state = assign_bowler(state, bowler)
        state = apply_delivery(state, DeliveryOutcome.hit(1)).state
        await _set_cycle_state(first, state, seq=115)
        snap = (await first.http.get("/api/matches/demo")).json()
        assert snap["predictionWindow"] == {"innings": 2, "nextOpenOver": 1}
        assert (
            await first.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 20, "bucket": "0-5"},
                headers=headers,
            )
        ).status_code == 409
        assert (
            await first.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 2, "over": 1, "bucket": "6-10"},
                headers=headers,
            )
        ).status_code == 201

    # Restart preserves the committed gate
    async with running_server(live_database) as second:
        snap2 = (await second.http.get("/api/matches/demo")).json()
        assert snap2["predictionWindow"] == {"innings": 2, "nextOpenOver": 1}


async def test_admin_new_match_voids_pending_predictions_and_resets_window(
    server: Server, live_engine: AsyncEngine
) -> None:
    fan = await fan_headers(server, "voidme@example.com")
    admin = await admin_headers(server, live_engine)
    await server.step(2)
    res = await server.http.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 3, "bucket": "6-10"},
        headers=fan,
    )
    assert res.status_code == 201

    reset_res = await server.http.post(
        "/api/matches/demo/simulate", json={"action": "new_match"}, headers=admin
    )
    assert reset_res.status_code == 200
    async with _sessions(server)() as session:
        row = (
            await session.execute(text("SELECT status, void_reason, settled_at FROM predictions"))
        ).one()
    assert row.status == "void"
    assert row.void_reason == "cycle_abandoned"
    assert row.settled_at is not None

    snap = (await server.http.get("/api/matches/demo")).json()
    assert snap["cycle"]["no"] == 2
    assert snap["predictionWindow"] == {"innings": 1, "nextOpenOver": 1}


async def test_tick_populates_hook_context_and_publishes_outbox(server: Server) -> None:
    seen: list[DeliveryContext] = []

    async def hook(ctx: DeliveryContext) -> None:
        seen.append(ctx)
        if ctx.over_completed:
            frame = '{"type":"over_settled","v":1,"cycle":1,"innings":1,"over":1,"runs":0,"bucket":"0-5","truncated":false}'
            oid = await live.insert_outbox(ctx.tx, "over_settled", frame)
            ctx.outbox.append((oid, frame))

    server.runtime.service.delivery_hooks.append(hook)
    # Bowl until the first over completes (at least 6 legal balls)
    async with server.connect("matchId=demo&since=0") as ws:
        for _ in range(15):
            result = await server.runtime.manual_step(None)
            if result.outbox:
                break
        assert seen and seen[0].ball_in_over == 1
        completed = [c for c in seen if c.over_completed]
        assert completed
        assert completed[0].over_runs is not None
        assert completed[0].over_complete is True
        # Ensure outbox frame was marked published promptly
        async with _sessions(server)() as session:
            unpublished = await session.scalar(
                text("SELECT count(*) FROM outbox_events WHERE published_at IS NULL")
            )
        assert unpublished == 0
        await ws.close()


# ------------------------------------------------------------------ concurrency


async def test_two_simultaneous_identical_predictions(server: Server) -> None:
    headers = await fan_headers(server, "race2@example.com")
    responses = await asyncio.gather(
        *(
            server.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 5, "bucket": "6-10"},
                headers=headers,
            )
            for _ in range(2)
        )
    )
    assert sorted(r.status_code for r in responses) == [201, 409]
    async with _sessions(server)() as session:
        assert await session.scalar(text("SELECT count(*) FROM predictions")) == 1


async def test_twenty_concurrent_identical_predictions_accept_exactly_one(
    server: Server,
) -> None:
    headers = await fan_headers(server, "race20@example.com")
    responses = await asyncio.gather(
        *(
            server.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 5, "bucket": "6-10"},
                headers=headers,
            )
            for _ in range(20)
        )
    )
    codes = [r.status_code for r in responses]
    assert codes.count(201) == 1
    assert codes.count(409) == 19
    async with _sessions(server)() as session:
        assert await session.scalar(text("SELECT count(*) FROM predictions")) == 1


async def test_different_users_predict_concurrently(server: Server) -> None:
    tokens = [await fan_headers(server, f"u{i}@example.com") for i in range(6)]
    responses = await asyncio.gather(
        *(
            server.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 5, "bucket": "11+"},
                headers=h,
            )
            for h in tokens
        )
    )
    assert all(r.status_code == 201 for r in responses)


async def test_lock_ordering_prediction_wins_vs_delivery_wins(server: Server) -> None:
    headers_a = await fan_headers(server, "locka@example.com")
    headers_b = await fan_headers(server, "lockb@example.com")

    # Case 1: prediction holds FOR SHARE first -> delivery waits -> prediction accepted
    async with _sessions(server)() as holder, holder.begin():
        await live.lock_stream_shared(holder)
        tick_task = asyncio.create_task(server.runtime.service.tick())
        await asyncio.sleep(0.1)
        assert not tick_task.done()  # blocked by FOR SHARE!
        uid = await holder.scalar(text("SELECT id FROM users WHERE email = 'locka@example.com'"))
        assert uid is not None
        res = await server.http.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=headers_a,
        )
        assert res.status_code == 201
    await tick_task  # now commits ball 1 of over 1, locking over 1

    # Case 2: delivery holds FOR UPDATE first -> prediction waits -> sees locked gate -> 409
    async with _sessions(server)() as writer, writer.begin():
        stream = await live.lock_stream(writer)
        assert stream.innings == 1 and stream.next_over_no == 2
        pred_task = asyncio.create_task(
            server.http.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 1, "bucket": "6-10"},
                headers=headers_b,
            )
        )
        await asyncio.sleep(0.1)
        assert not pred_task.done()  # blocked by FOR UPDATE!
    late = await pred_task
    assert late.status_code == 409 and late.json()["code"] == "PREDICTION_CLOSED"


async def test_transaction_rollback_leaves_no_partial_prediction(server: Server) -> None:
    headers = await fan_headers(server, "rb@example.com")
    del headers
    async with _sessions(server)() as session:
        uid = await session.scalar(text("SELECT id FROM users WHERE email = 'rb@example.com'"))
        cid = await session.scalar(text("SELECT cycle_id FROM match_streams WHERE id = 1"))
    with pytest.raises(RuntimeError):
        async with _sessions(server)() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, bucket) "
                    "VALUES (1, :u, :c, 1, 2, '0-5')"
                ),
                {"u": uid, "c": cid},
            )
            raise RuntimeError("boom")
    async with _sessions(server)() as session:
        assert await session.scalar(text("SELECT count(*) FROM predictions")) == 0


# ------------------------------------------------------------------ lease logging


async def test_lease_renewal_logs_failure_and_expiry(
    live_database: str, sessions: async_sessionmaker[AsyncSession], caplog: pytest.LogCaptureFixture
) -> None:
    settings = make_settings(
        database_url=live_database,
        lease_ttl_s=1.0,
        lease_renew_s=0.1,
        tail_poll_ms=250,
    )
    runtime = LiveRuntime(sessions, settings, instance_id="diag:1:test")
    await runtime.service.initialize()
    lease = Lease("diag:1:test", 1)

    calls = {"n": 0}

    async def fake_renew(_: Lease) -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("temporary network blip")
        return False

    runtime.service.renew_lease = fake_renew  # type: ignore[method-assign]
    with (
        caplog.at_level(logging.WARNING, logger="krikbuzz.app.live.runtime"),
        pytest.raises(Exception, match="lease_expired_or_replaced"),
    ):
        await runtime._renew_loop(lease)
    messages = [r.getMessage() for r in caplog.records]
    assert "lease_renew_failed" in messages
    assert "lease_expired_or_replaced" in messages
    # Ensure no credentials or URLs leaked into logs
    assert all("postgres" not in str(vars(r)) for r in caplog.records)


async def test_lease_renewal_logs_delay_and_recovery(
    live_database: str, sessions: async_sessionmaker[AsyncSession], caplog: pytest.LogCaptureFixture
) -> None:
    settings = make_settings(
        database_url=live_database,
        lease_ttl_s=1.0,
        lease_renew_s=0.1,
        tail_poll_ms=250,
    )
    runtime = LiveRuntime(sessions, settings, instance_id="diag:2:test")
    await runtime.service.initialize()
    lease = Lease("diag:2:test", 1)

    calls = {"n": 0}

    async def fake_renew(_: Lease) -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("blip")
        if calls["n"] == 2:
            await asyncio.sleep(0.18)  # exceeds 1.5 * 0.1s delay threshold
            return True
        return False

    runtime.service.renew_lease = fake_renew  # type: ignore[method-assign]
    with (
        caplog.at_level(logging.INFO, logger="krikbuzz.app.live.runtime"),
        pytest.raises(Exception, match="lease_expired_or_replaced"),
    ):
        await runtime._renew_loop(lease)
    messages = [r.getMessage() for r in caplog.records]
    assert "lease_renew_failed" in messages
    assert "lease_renew_delayed" in messages
    assert "lease_renew_recovered" in messages
