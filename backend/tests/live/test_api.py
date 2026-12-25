"""HTTP and WebSocket contract, over real sockets, against PostgreSQL."""

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import websockets
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.live.server import (
    Server,
    admin_headers,
    collect,
    fan_headers,
    recv_json,
    running_server,
)

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def server(live_engine: AsyncEngine, live_database: str) -> AsyncIterator[Server]:
    async with running_server(live_database, replay_chunk=7) as s:
        yield s


# ----------------------------------------------------------------------- REST


async def test_health_and_ready_are_unchanged(server: Server) -> None:
    health = await server.http.get("/api/health")
    assert health.status_code == 200
    assert health.content == b'{"status":"ok"}'
    ready = await server.http.get("/api/ready")
    assert ready.status_code == 200 and ready.json() == {"ready": True}


async def test_matches_lists_the_demo_match_without_authentication(server: Server) -> None:
    await server.step(3)
    response = await server.http.get("/api/matches")
    assert response.status_code == 200
    (match,) = response.json()["matches"]
    assert match["id"] == "demo" and match["simulated"] is True
    assert match["latestSeq"] == 3 and match["cycle"] == 1
    assert len(match["teams"]) == 2


async def test_snapshot_reports_one_consistent_point(server: Server) -> None:
    await server.step(20)
    snap = (await server.http.get("/api/matches/demo")).json()
    assert snap["latestSeq"] == 20 and snap["cycleStartSeq"] == 1
    assert snap["cycle"]["no"] == 1 and snap["scoreboard"]["innings"] == 1
    assert snap["recent"][-1]["seq"] == 20
    last_recent = snap["recent"][-1]
    assert last_recent["batterName"] and last_recent["bowlerName"]
    assert isinstance(last_recent["over"], int) and last_recent["over"] >= 1
    assert isinstance(last_recent["legalBallsInOver"], int)
    assert isinstance(last_recent["isLegal"], bool)
    assert "/" in last_recent["scoreAfterText"]
    assert "wicketText" in last_recent
    partnership = snap["scoreboard"]["partnership"]
    assert partnership is not None and len(partnership["batters"]) == 2
    assert all(b["id"] and b["name"] for b in partnership["batters"])
    assert snap["scoreboard"]["striker"]["name"] and snap["scoreboard"]["bowler"]["name"]
    text = json.dumps(snap)
    assert "password" not in text and "jwt" not in text.lower()


async def test_unknown_match_is_404_everywhere(server: Server) -> None:
    for path in ("/api/matches/nope", "/api/matches/nope/balls?since=0"):
        response = await server.http.get(path)
        assert response.status_code == 404
        assert response.json()["code"] == "MATCH_NOT_FOUND"


async def test_balls_empty_history_has_the_exact_shape(server: Server) -> None:
    response = await server.http.get("/api/matches/demo/balls?since=0")
    assert response.status_code == 200
    assert response.content == b'{"balls":[]}'


async def test_balls_since_is_exclusive_and_ordered_across_chunks(server: Server) -> None:
    await server.step(30)  # replay_chunk=7 in this fixture: several chunks per response
    everything = (await server.http.get("/api/matches/demo/balls?since=0")).json()["balls"]
    assert [b["seq"] for b in everything] == list(range(1, 31))
    assert "type" not in everything[0] and everything[0]["matchId"] == "demo"
    after = (await server.http.get("/api/matches/demo/balls?since=12")).json()["balls"]
    assert [b["seq"] for b in after] == list(range(13, 31))  # 12 itself is excluded
    assert (await server.http.get("/api/matches/demo/balls?since=30")).json() == {"balls": []}
    assert (await server.http.get("/api/matches/demo/balls?since=99999")).json() == {"balls": []}
    assert (await server.http.get("/api/matches/demo/balls")).json()["balls"][0]["seq"] == 1


async def test_balls_limit_is_opt_in_and_reports_more(server: Server) -> None:
    await server.step(10)
    page = (await server.http.get("/api/matches/demo/balls?since=2&limit=3")).json()
    assert [b["seq"] for b in page["balls"]] == [3, 4, 5] and page["hasMore"] is True
    last = (await server.http.get("/api/matches/demo/balls?since=7&limit=50")).json()
    assert [b["seq"] for b in last["balls"]] == [8, 9, 10] and "hasMore" not in last
    plain = (await server.http.get("/api/matches/demo/balls?since=0")).json()
    assert len(plain["balls"]) == 10 and "hasMore" not in plain  # no default cap


@pytest.mark.parametrize(
    "query",
    ["since=-1", "since=abc", "since=1.5", "since=99999999999999999999", "since=0&limit=0",
     "since=0&limit=x", "since=0x10", "since=1e3"],
)  # fmt: skip
async def test_balls_rejects_bad_parameters(server: Server, query: str) -> None:
    response = await server.http.get(f"/api/matches/demo/balls?{query}")
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_history_is_not_reset_by_a_new_match(
    server: Server, live_engine: AsyncEngine
) -> None:
    await server.step(6)
    await server.runtime.new_match(None)
    await server.step(4)
    seqs = [
        b["seq"] for b in (await server.http.get("/api/matches/demo/balls?since=0")).json()["balls"]
    ]
    assert seqs == list(range(1, 11))
    cycles = {
        b["cycle"]
        for b in (await server.http.get("/api/matches/demo/balls?since=0")).json()["balls"]
    }
    assert cycles == {1, 2}


async def test_history_streams_gzip_when_asked(server: Server) -> None:
    await server.step(12)
    response = await server.http.get(
        "/api/matches/demo/balls?since=0", headers={"Accept-Encoding": "gzip"}
    )
    assert response.headers.get("content-encoding") == "gzip"
    assert len(response.json()["balls"]) == 12


async def test_freshness_reflects_the_last_delivery(server: Server) -> None:
    empty = await server.http.get("/api/freshness")
    assert empty.status_code == 503 and empty.json()["latestSeq"] == 0  # nothing played yet
    await server.step(1)
    fresh = await server.http.get("/api/freshness")
    body = fresh.json()
    assert fresh.status_code == 200
    assert set(body) == {"latestSeq", "lastBallAt", "serverTime", "ageMs"}
    assert body["latestSeq"] == 1 and 0 <= body["ageMs"] < 5000


# ----------------------------------------------------------------- authorization


async def test_simulate_requires_an_administrator(server: Server, live_engine: AsyncEngine) -> None:
    anonymous = await server.http.post("/api/matches/demo/simulate", json={})
    assert anonymous.status_code == 401
    fan = await server.http.post(
        "/api/matches/demo/simulate", json={}, headers=await fan_headers(server)
    )
    assert fan.status_code == 403 and fan.json()["code"] == "FORBIDDEN"
    assert (await server.http.get("/api/freshness")).json()["latestSeq"] == 0  # nothing changed

    admin = await admin_headers(server, live_engine)
    ok = await server.http.post("/api/matches/demo/simulate", json={}, headers=admin)
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "ok" and body["action"] == "step"
    assert body["simulator"]["latestSeq"] == 1 and body["simulator"]["intervalMs"] == 2800
    assert "owner" not in json.dumps(body)


async def test_administrator_actions(server: Server, live_engine: AsyncEngine) -> None:
    admin = await admin_headers(server, live_engine)
    url = "/api/matches/demo/simulate"
    empty_body = await server.http.post(url, headers=admin)  # no body at all means "step"
    assert empty_body.status_code == 200 and empty_body.json()["simulator"]["latestSeq"] == 1
    await asyncio.sleep(0.6)  # one command per half second stays inside the rate limit
    interval = await server.http.post(
        url, json={"action": "set_interval", "intervalMs": 1500}, headers=admin
    )
    assert interval.json()["simulator"]["intervalMs"] == 1500
    await asyncio.sleep(0.6)
    new = await server.http.post(url, json={"action": "new_match"}, headers=admin)
    assert new.json()["simulator"]["cycle"] == 2 and new.json()["simulator"]["latestSeq"] == 1
    for body in (
        {"action": "explode"},
        {"action": "set_interval"},
        {"action": "set_interval", "intervalMs": 10},
    ):
        await asyncio.sleep(0.6)
        bad = await server.http.post(url, json=body, headers=admin)
        assert bad.status_code == 400, body
    # nobody can choose scores or sequence numbers: such fields are simply ignored
    await asyncio.sleep(0.6)
    sneaky = await server.http.post(
        url, json={"action": "step", "seq": 999, "runs": 500}, headers=admin
    )
    assert sneaky.json()["simulator"]["latestSeq"] == 2
    status = await server.http.get("/api/admin/status", headers=admin)
    assert status.status_code == 200 and status.json()["instance"]["subscribers"] == 0
    assert (await server.http.get("/api/admin/status")).status_code == 401
    assert (
        await server.http.get("/api/admin/status", headers=await fan_headers(server))
    ).status_code == 403


async def test_simulate_unknown_match_and_rate_limit(
    server: Server, live_engine: AsyncEngine
) -> None:
    admin = await admin_headers(server, live_engine)
    assert (await server.http.post("/api/matches/nope/simulate", headers=admin)).status_code == 404
    statuses = [
        (await server.http.post("/api/matches/demo/simulate", headers=admin)).status_code
        for _ in range(8)
    ]
    assert 429 in statuses and 200 in statuses


async def test_concurrent_admin_steps_make_distinct_sequence_numbers(
    server: Server, live_engine: AsyncEngine
) -> None:
    results = await asyncio.gather(*(server.runtime.manual_step(None) for _ in range(12)))
    assert sorted(r.seq for r in results) == list(range(1, 13))


# ------------------------------------------------------------------- WebSocket


async def test_websocket_sync_then_live_deliveries(server: Server) -> None:
    await server.step(2)
    async with server.connect("matchId=demo&since=2") as ws:
        sync = await recv_json(ws)
        assert sync["type"] == "sync" and sync["latestSeq"] == 2 and sync["v"] == 1
        done = await recv_json(ws)
        assert done["type"] == "replay_complete" and done["count"] == 0
        await server.step(2)
        frames = []
        while len([f for f in frames if f["type"] == "ball"]) < 2:
            frames.append(await recv_json(ws))
        balls = [f for f in frames if f["type"] == "ball"]
        assert [b["seq"] for b in balls] == [3, 4]
        first = balls[0]
        assert first["type"] == "ball" and first["v"] == 1 and first["matchId"] == "demo"
        for key in ("cycle", "innings", "over", "ballInOver", "legalBallsInOver", "label", "isLegal",
                    "batter", "nonStriker", "bowler", "runsOffBat", "extras", "totalRuns", "boundary",
                    "isFreeHit", "wicket", "scoreAfter", "target", "inningsEnd", "result", "timestamp",
                    "commentaryStatus"):  # fmt: skip
            assert key in first, key


async def test_websocket_replays_history_in_order(server: Server) -> None:
    await server.step(40)
    async with server.connect("matchId=demo&since=5") as ws:
        frames = await collect(ws, "replay_complete")
    seqs = [f["seq"] for f in frames if f["type"] == "ball"]
    assert seqs == list(range(6, 41))
    assert frames[-1]["fromSeq"] == 6 and frames[-1]["toSeq"] == 40 and frames[-1]["count"] == 35


async def test_snapshot_then_websocket_recovers_what_committed_in_between(server: Server) -> None:
    await server.step(10)
    snapshot = (await server.http.get("/api/matches/demo")).json()
    await server.step(3)  # committed between the snapshot and the socket
    async with server.connect(f"matchId=demo&since={snapshot['latestSeq']}") as ws:
        frames = await collect(ws, "replay_complete")
        assert [f["seq"] for f in frames if f["type"] == "ball"] == [11, 12, 13]
        await server.step(1)
        assert (await collect(ws, "ball"))[-1]["seq"] == 14


async def test_deliveries_committed_during_replay_arrive_once_and_in_order(server: Server) -> None:
    await server.step(60)
    stepping = asyncio.create_task(server.step(25))  # commits race with the replay
    async with server.connect("matchId=demo&since=0") as ws:
        seqs: list[int] = []
        async with asyncio.timeout(10):
            while len(seqs) < 85:
                frame = await recv_json(ws)
                if frame["type"] == "ball":
                    seqs.append(frame["seq"])
    await stepping
    assert seqs == list(range(1, 86))


async def test_many_reconnects_while_deliveries_flow(server: Server) -> None:
    stepping = asyncio.create_task(_steady_steps(server, 60))
    applied = 0
    try:
        async with asyncio.timeout(20):
            while applied < 60:
                async with server.connect(f"matchId=demo&since={applied}") as ws:
                    for _ in range(8):  # take a few frames, then drop the connection
                        frame = await recv_json(ws)
                        if frame["type"] == "ball":
                            assert frame["seq"] == applied + 1
                            applied = frame["seq"]
                            if applied >= 60:
                                break
    finally:
        await stepping
    assert applied == 60


async def _steady_steps(server: Server, count: int) -> None:
    for _ in range(count):
        await server.step(1)
        await asyncio.sleep(0.02)


async def test_commit_without_a_notification_still_reaches_clients(server: Server) -> None:
    async with server.connect("matchId=demo&since=0") as ws:
        await collect(ws, "replay_complete")
        await server.runtime.service.tick()  # committed, but never announced to the hub
        frames = await collect(ws, "ball")  # found by the reconciliation poll
        assert frames[-1]["seq"] == 1


async def test_heartbeat_and_no_top_level_seq_on_other_frames(server: Server) -> None:
    async with server.connect() as ws:
        frames = await collect(ws, "heartbeat")
    for frame in frames:
        if frame["type"] != "ball":
            assert "seq" not in frame
    assert frames[-1]["latestSeq"] == 0 and frames[-1]["v"] == 1


async def test_match_transition_reaches_live_clients_on_new_match(server: Server) -> None:
    await server.step(3)
    async with server.connect("matchId=demo&since=3") as ws:
        await collect(ws, "replay_complete")
        await server.runtime.new_match(None)
        events = [(await collect(ws, "match_transition"))[-1] for _ in range(2)]
    assert [(e["event"], e["cycle"]) for e in events] == [
        ("cycle_abandoned", 1),
        ("cycle_started", 2),
    ]
    assert events[0]["ballSeq"] == 3


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("matchId=nope&since=0", 4404),
        ("matchId=demo&since=abc", 4400),
        ("matchId=demo&since=-3", 4400),
        ("matchId=demo&since=1.5", 4400),
        ("since=0", 4400),
        ("matchId=&since=0", 4400),
    ],
)
async def test_invalid_subscription_gets_an_error_frame_and_a_policy_close(
    server: Server, query: str, code: int
) -> None:
    async with server.connect(query) as ws:
        frame = await recv_json(ws)
        assert frame["type"] == "error" and frame["code"] and "seq" not in frame
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await ws.recv()
    assert closed.value.rcvd is not None and closed.value.rcvd.code == code


async def test_websocket_origin_policy(server: Server) -> None:
    async with server.connect(additional_headers={"Origin": "http://localhost:5173"}) as ws:
        assert (await recv_json(ws))["type"] == "sync"
    async with server.connect() as ws:  # a non-browser client sends no Origin
        assert (await recv_json(ws))["type"] == "sync"
    with pytest.raises(websockets.InvalidStatus):
        async with server.connect(additional_headers={"Origin": "https://evil.example"}):
            pass


async def test_a_client_ahead_of_the_stream_is_told_to_resync(server: Server) -> None:
    await server.step(3)
    async with server.connect("matchId=demo&since=500") as ws:
        sync = await recv_json(ws)
    assert sync["sinceAhead"] is True and sync["latestSeq"] == 3


async def test_disconnected_clients_are_cleaned_up(server: Server) -> None:
    sockets = [await server.connect().__aenter__() for _ in range(10)]
    for ws in sockets:
        await recv_json(ws)
    async with asyncio.timeout(3):
        while server.runtime.hub.subscriber_count() < 10:
            await asyncio.sleep(0.01)
    for ws in sockets:
        await ws.close()
    async with asyncio.timeout(5):
        while server.runtime.hub.subscriber_count() > 0:
            await asyncio.sleep(0.01)


async def test_server_shutdown_closes_sockets_with_service_restart(
    live_engine: AsyncEngine, live_database: str
) -> None:
    async with running_server(live_database) as server:
        ws = await server.connect().__aenter__()
        await collect(ws, "replay_complete")
    with pytest.raises(websockets.ConnectionClosed) as closed:
        while True:
            await asyncio.wait_for(ws.recv(), 5)
    assert closed.value.rcvd is not None and closed.value.rcvd.code == 1012


async def test_restart_resumes_the_match_and_clients_continue_from_their_sequence(
    live_engine: AsyncEngine, live_database: str
) -> None:
    async with running_server(live_database) as first:
        await first.step(15)
    async with running_server(live_database) as second:
        assert (await second.http.get("/api/matches/demo")).json()["latestSeq"] == 15
        async with second.connect("matchId=demo&since=10") as ws:
            frames = await collect(ws, "replay_complete")
            assert [f["seq"] for f in frames if f["type"] == "ball"] == [11, 12, 13, 14, 15]
            await second.step(1)
            assert (await collect(ws, "ball"))[-1]["seq"] == 16
