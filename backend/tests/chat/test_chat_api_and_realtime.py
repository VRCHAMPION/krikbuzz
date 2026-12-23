"""End-to-end PostgreSQL + real uvicorn + WebSocket tests for Phase 08A fan chat."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.app.auth.tokens import TokenService
from krikbuzz.app.chat.moderation import ModerationService
from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.hub import Hub
from krikbuzz.infra.db import chat as chat_db
from krikbuzz.infra.llm import LLMTimeout, LLMUnavailable
from tests.auth.helpers import bearer, set_user
from tests.chat.conftest import FakeLLMProvider, count_chat_rows, create_fan, install_moderation
from tests.conftest import TEST_JWT_SECRET
from tests.live.hub_helpers import FakeConn, MemStore, until
from tests.live.server import admin_headers, collect, running_server

pytestmark = pytest.mark.db
REDIS_URL = os.environ.get("REDIS_TEST_URL", "redis://127.0.0.1:6380/0")


# --- authentication & authorization -----------------------------------------------------------


async def test_chat_auth_roles_disabled_expired_and_impersonation(
    live_database: str, live_engine: AsyncEngine
) -> None:
    async with running_server(live_database) as server:
        llm = FakeLLMProvider()
        install_moderation(server, ModerationService(llm))

        # Missing token -> 401
        r = await server.http.post("/api/matches/demo/chat", json={"text": "Hello"})
        assert r.status_code == 401

        # Invalid token -> 401
        r = await server.http.post(
            "/api/matches/demo/chat",
            json={"text": "Hello"},
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        assert r.status_code == 401

        # Expired token -> 401
        fan_hdr, fan_id = await create_fan(server, "exp@example.com", "Expired")
        expired_tok = (
            TokenService(
                secret=TEST_JWT_SECRET,
                issuer="krikbuzz",
                audience="krikbuzz-web",
                ttl=timedelta(seconds=-10),
            )
            .issue(__import__("uuid").UUID(fan_id))
            .token
        )
        r = await server.http.post(
            "/api/matches/demo/chat",
            json={"text": "Hello"},
            headers=bearer(expired_tok),
        )
        assert r.status_code == 401
        assert r.json()["code"] == "TOKEN_EXPIRED"

        # Disabled account -> 401
        await set_user(live_engine, fan_id, is_active=False)
        r = await server.http.post(
            "/api/matches/demo/chat", json={"text": "Hello"}, headers=fan_hdr
        )
        assert r.status_code == 401

        # Author impersonation fields ignored; server uses token user.
        priya_hdr, priya_id = await create_fan(server, "priya@example.com", "Priya")
        r = await server.http.post(
            "/api/matches/demo/chat",
            json={
                "text": "What a shot!",
                "userId": "00000000-0000-0000-0000-000000000000",
                "user": {"id": "fake", "name": "Spoofed"},
                "status": "approved",
            },
            headers=priya_hdr,
        )
        assert r.status_code == 201, r.text
        msg = r.json()["message"]
        assert msg["user"]["id"] == priya_id
        assert msg["user"]["name"] == "Priya"

        # Admin is also allowed to chat.
        adm_hdr = await admin_headers(server, live_engine)
        r = await server.http.post(
            "/api/matches/demo/chat", json={"text": "Welcome everyone!"}, headers=adm_hdr
        )
        assert r.status_code == 201


# --- validation, Unicode, XSS, 404, 413 -------------------------------------------------------


async def test_chat_validation_body_limit_unicode_and_plain_xss(live_database: str) -> None:
    async with running_server(live_database) as server:
        install_moderation(server, ModerationService(FakeLLMProvider()))
        hdr, _ = await create_fan(server, "val@example.com", "Validator")

        # Unknown match -> 404
        assert (
            await server.http.post("/api/matches/nope/chat", json={"text": "Hi"}, headers=hdr)
        ).status_code == 404
        assert (await server.http.get("/api/matches/nope/chat")).status_code == 404

        # Validation failures -> 400 and NEVER counted toward rate limit.
        for body, code in [
            ({}, "INVALID_MESSAGE"),
            ({"text": 42}, "INVALID_MESSAGE"),
            ({"text": ""}, "EMPTY_MESSAGE"),
            ({"text": "   "}, "EMPTY_MESSAGE"),
            ({"text": "a" * 281}, "MESSAGE_TOO_LONG"),
            ({"text": "line1\nline2"}, "INVALID_MESSAGE"),
        ]:
            r = await server.http.post("/api/matches/demo/chat", json=body, headers=hdr)
            assert r.status_code == 400, r.text
            assert r.json()["code"] == code

        # Oversized body (> 4 KB) -> 413
        big = await server.http.post(
            "/api/matches/demo/chat",
            content='{"text":"' + ("x" * 4500) + '"}',
            headers={**hdr, "Content-Type": "application/json"},
        )
        assert big.status_code == 413

        # Hindi, Hinglish, emojis, and HTML/script stored verbatim as plain text.
        samples = [
            "अरे भाई क्या छक्का मारा! 🔥",
            "Arre yaar bowling tight hai",
            "Nice catch! <script>alert(1)</script>",
            "msg4",
            "msg5",
        ]
        for text_val in samples:
            r = await server.http.post(
                "/api/matches/demo/chat", json={"text": text_val}, headers=hdr
            )
            assert r.status_code == 201, r.text
            assert r.json()["message"]["text"] == text_val

        # Public history readable without auth.
        hist = await server.http.get("/api/matches/demo/chat")
        assert hist.status_code == 200
        assert [m["text"] for m in hist.json()["messages"]][-len(samples) :] == samples


# --- rolling 10s rate limit & concurrency -----------------------------------------------------


async def test_rolling_rate_limit_twenty_concurrent_and_independent_users(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        llm = FakeLLMProvider()
        install_moderation(server, ModerationService(llm))
        u1, _ = await create_fan(server, "u1@example.com", "UserOne")
        u2, _ = await create_fan(server, "u2@example.com", "UserTwo")

        async def send(hdr: dict[str, str], idx: int) -> Any:
            return await server.http.post(
                "/api/matches/demo/chat", json={"text": f"concurrent {idx}"}, headers=hdr
            )

        # 20 simultaneous valid messages from one account -> strictly 5 accepted, 15 limited.
        responses = await asyncio.gather(*(send(u1, i) for i in range(20)))
        ok = [r for r in responses if r.status_code == 201]
        limited = [r for r in responses if r.status_code == 429]
        assert len(ok) == 5
        assert len(limited) == 15
        for r in limited:
            assert r.json()["code"] == "RATE_LIMITED"
            assert int(r.headers["retry-after"]) >= 1
        # LLM was called ONLY for the 5 admitted requests, never for the 15 rate-limited ones.
        assert len(llm.calls) == 5

        # Different user remains completely independent.
        r2 = await send(u2, 0)
        assert r2.status_code == 201


async def test_rolling_window_boundary_and_failure_counting_semantics(
    live_database: str,
) -> None:
    # Shorten window to 0.8s to verify exact rolling expiry without sleeping 10s.
    async with running_server(live_database, chat_rate_window_s=0.8, chat_rate_limit=5) as server:
        llm = FakeLLMProvider()
        install_moderation(server, ModerationService(llm))
        hdr, _ = await create_fan(server, "roll@example.com", "Roller")

        # 4 approved + 1 rejected (422) = 5 counted.
        for i in range(4):
            r = await server.http.post(
                "/api/matches/demo/chat", json={"text": f"ok {i}"}, headers=hdr
            )
            assert r.status_code == 201
        rej = await server.http.post(
            "/api/matches/demo/chat", json={"text": "fuuuuuck"}, headers=hdr
        )
        assert rej.status_code == 422
        assert rej.json()["code"] == "MESSAGE_REJECTED"
        assert rej.json()["category"] == "harassment"

        # 6th message blocked with 429.
        r6 = await server.http.post("/api/matches/demo/chat", json={"text": "blocked"}, headers=hdr)
        assert r6.status_code == 429

        # Wait until oldest leaves the 0.8s window -> allowed again.
        await asyncio.sleep(0.9)
        r7 = await server.http.post("/api/matches/demo/chat", json={"text": "allowed"}, headers=hdr)
        assert r7.status_code == 201

    # 503 moderation outage MUST delete reservation and NOT consume quota.
    async with running_server(live_database) as server:
        llm = FakeLLMProvider()
        install_moderation(server, ModerationService(llm, max_retries=0))
        hdr, _ = await create_fan(server, "outage@example.com", "Outage")

        llm.responses = [LLMTimeout("slow")]
        r_fail = await server.http.post("/api/matches/demo/chat", json={"text": "hi"}, headers=hdr)
        assert r_fail.status_code == 503
        assert r_fail.json()["code"] == "MODERATION_UNAVAILABLE"
        assert "retry-after" in r_fail.headers
        assert await count_chat_rows(server, status="pending") == 0

        # Still allowed all 5 slots after the 503.
        for i in range(5):
            r = await server.http.post(
                "/api/matches/demo/chat", json={"text": f"post-outage {i}"}, headers=hdr
            )
            assert r.status_code == 201


async def test_multi_instance_rate_limit_and_expired_cleanup(live_database: str) -> None:
    async with (
        running_server(live_database) as s1,
        running_server(live_database) as s2,
    ):
        install_moderation(s1, ModerationService(FakeLLMProvider()))
        install_moderation(s2, ModerationService(FakeLLMProvider()))
        hdr, uid = await create_fan(s1, "multi@example.com", "Multi")

        # 3 on instance 1 + 2 on instance 2 = 5 total; 6th on instance 2 -> 429.
        for i in range(3):
            assert (
                await s1.http.post("/api/matches/demo/chat", json={"text": f"a{i}"}, headers=hdr)
            ).status_code == 201
        for i in range(2):
            assert (
                await s2.http.post("/api/matches/demo/chat", json={"text": f"b{i}"}, headers=hdr)
            ).status_code == 201
        r6 = await s2.http.post("/api/matches/demo/chat", json={"text": "b2"}, headers=hdr)
        assert r6.status_code == 429

        # Seed a stale pending row (>60s) and old rejected row (>7d); cleanup handles both.
        async with s1.app.state.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, received_at) "
                    "VALUES (1, :u, 'stale pending', 'pending', "
                    "clock_timestamp() - interval '120 seconds')"
                ),
                {"u": __import__("uuid").UUID(uid)},
            )
            await session.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, category, "
                    "received_at, decided_at) VALUES (1, :u, 'old abuse', 'rejected', 'harassment', "
                    "clock_timestamp() - interval '8 days', clock_timestamp() - interval '8 days')"
                ),
                {"u": __import__("uuid").UUID(uid)},
            )
            deleted, redacted = await chat_db.cleanup_expired(session)
        assert deleted == 1
        assert redacted == 1


# --- moderation fail-closed + WebSocket isolation + commit-ordered catch-up -------------------


async def test_moderation_reject_unavailable_and_realtime_coexistence(live_database: str) -> None:
    async with running_server(live_database) as server:
        # Step 1: default unconfigured provider fails closed (503).
        hdr, _ = await create_fan(server, "rt@example.com", "Realtime")
        r_unconf = await server.http.post(
            "/api/matches/demo/chat", json={"text": "Hello match!"}, headers=hdr
        )
        assert r_unconf.status_code == 503
        assert r_unconf.json()["code"] == "MODERATION_UNAVAILABLE"

        # Install controllable fake LLM.
        llm = FakeLLMProvider()
        install_moderation(server, ModerationService(llm, max_retries=0))

        # Two connected WebSocket clients.
        async with (
            server.connect("matchId=demo&since=0") as ws1,
            server.connect("matchId=demo&since=0") as ws2,
        ):
            await collect(ws1, "replay_complete")
            await collect(ws2, "replay_complete")

            # Live delivery before chat (ignore interleaved heartbeats).
            seq1 = (await server.step(1))[0]
            b1 = next(f for f in await collect(ws1, "ball") if f["type"] == "ball")
            b2 = next(f for f in await collect(ws2, "ball") if f["type"] == "ball")
            assert b1["seq"] == seq1
            assert b2["seq"] == seq1

            # Rejected message -> 422, absent from DB history AND WebSocket!
            llm.responses = [{"decision": "reject", "category": "hate", "confidence": 0.96}]
            r_rej = await server.http.post(
                "/api/matches/demo/chat", json={"text": "insulting remark"}, headers=hdr
            )
            assert r_rej.status_code == 422
            assert r_rej.json()["category"] == "hate"

            # Provider outage -> 503, absent from DB history AND WebSocket!
            llm.responses = [LLMUnavailable("down")]
            r_down = await server.http.post(
                "/api/matches/demo/chat", json={"text": "during outage"}, headers=hdr
            )
            assert r_down.status_code == 503

            before_hist = (await server.http.get("/api/matches/demo/chat?limit=100")).json()
            base_cursor = before_hist["nextCursor"] or 0

            # Approved message arrives on BOTH clients without top-level `seq`.
            r_ok = await server.http.post(
                "/api/matches/demo/chat", json={"text": "What a brilliant six!"}, headers=hdr
            )
            assert r_ok.status_code == 201
            sent = r_ok.json()["message"]

            def _is_chat(frame: dict[str, Any]) -> bool:
                return frame["type"] == "chat"

            f1 = next(f for f in await collect(ws1, "chat") if _is_chat(f))
            f2 = next(f for f in await collect(ws2, "chat") if _is_chat(f))
            assert "seq" not in f1
            assert f1["message"]["id"] == sent["id"]
            assert f2["message"]["text"] == "What a brilliant six!"
            assert f1["message"]["cursor"] == base_cursor + 1

            # History includes approved message and excludes rejected/outage messages.
            hist = (await server.http.get("/api/matches/demo/chat?limit=100")).json()
            hist_ids = {m["id"] for m in hist["messages"]}
            hist_texts = {m["text"] for m in hist["messages"]}
            assert sent["id"] in hist_ids
            assert "insulting remark" not in hist_texts
            assert "during outage" not in hist_texts

            # Next ball is strictly seq1 + 1 (chat never advances ball sequence!).
            seq2 = (await server.step(1))[0]
            assert seq2 == seq1 + 1
            next_b = next(f for f in await collect(ws1, "ball") if f["type"] == "ball")
            assert next_b["seq"] == seq2


async def test_commit_ordered_approved_seq_and_before_after_pagination(live_database: str) -> None:
    async with running_server(live_database) as server:
        llm = FakeLLMProvider(per_text_delay={"slow": 0.45, "fast": 0.0})
        install_moderation(server, ModerationService(llm))
        u1, _ = await create_fan(server, "slow@example.com", "Slow")
        u2, _ = await create_fan(server, "fast@example.com", "Fast")

        base_cursor = (await server.http.get("/api/matches/demo/chat?limit=100")).json()[
            "nextCursor"
        ] or 0

        # Launch slow first (gets lower DB id), fast second (commits first!).
        slow_task = asyncio.create_task(
            server.http.post("/api/matches/demo/chat", json={"text": "slow"}, headers=u1)
        )
        await asyncio.sleep(0.05)
        fast_resp = await server.http.post(
            "/api/matches/demo/chat", json={"text": "fast"}, headers=u2
        )
        assert fast_resp.status_code == 201
        fast_cursor = fast_resp.json()["message"]["cursor"]
        assert fast_cursor == base_cursor + 1

        # Wait for slow to commit second -> gets higher approved_seq!
        slow_resp = await slow_task
        assert slow_resp.status_code == 201
        slow_msg = slow_resp.json()["message"]
        assert slow_msg["cursor"] == base_cursor + 2

        # Catch-up with after=1 MUST return "slow" even though its row id < fast's row id!
        caught = (await server.http.get(f"/api/matches/demo/chat?after={fast_cursor}")).json()
        assert [m["text"] for m in caught["messages"]] == ["slow"]

        # Add one more message and test before= pagination.
        third = (
            await server.http.post("/api/matches/demo/chat", json={"text": "third"}, headers=u2)
        ).json()["message"]
        page = (
            await server.http.get(f"/api/matches/demo/chat?before={third['id']}&limit=1")
        ).json()
        assert [m["text"] for m in page["messages"]] == ["slow"]
        assert page["hasMore"] is True


async def test_slow_moderation_does_not_delay_live_ball_delivery(live_database: str) -> None:
    async with running_server(live_database) as server:
        llm = FakeLLMProvider(delay_s=1.2)
        install_moderation(server, ModerationService(llm))
        hdr, _ = await create_fan(server, "slowmod@example.com", "SlowMod")

        async with server.connect("matchId=demo&since=0") as ws:
            await collect(ws, "replay_complete")
            chat_task = asyncio.create_task(
                server.http.post("/api/matches/demo/chat", json={"text": "slow chat"}, headers=hdr)
            )
            await asyncio.sleep(0.05)

            # Deliver a ball while moderation is sleeping for 1.2s.
            t0 = time.perf_counter()
            seq = (await server.step(1))[0]
            frames = await collect(ws, "ball")
            ball_ms = (time.perf_counter() - t0) * 1000
            assert any(f["type"] == "ball" and f["seq"] == seq for f in frames)
            assert ball_ms < 500, f"ball delivery was delayed by moderation: {ball_ms:.1f}ms"
            assert not chat_task.done()

            chat_resp = await chat_task
            assert chat_resp.status_code == 201


async def test_chat_event_crosses_redis_instances() -> None:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=2)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not reachable for tests")

    topic = f"krikbuzz:chat-test:{os.getpid()}"
    store = MemStore(0)
    hub_a = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    hub_b = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    bus_a = RedisBus(client, "inst-a", topic=topic)
    bus_b = RedisBus(client, "inst-b", topic=topic)
    await hub_a.start()
    await hub_b.start()
    await bus_a.start(
        hub_a.channels["demo"].ingest, lambda f: asyncio.sleep(0), lambda: asyncio.sleep(0)
    )

    async def on_evt_b(frame: str) -> None:
        hub_b.channels["demo"].ingest_event(frame)

    await bus_b.start(hub_b.channels["demo"].ingest, on_evt_b, lambda: asyncio.sleep(0))
    await until(lambda: bus_a.connected and bus_b.connected)
    try:
        conn = FakeConn()
        task = asyncio.create_task(hub_b.channels["demo"].serve(conn, None))
        await conn.wait_for("replay_complete")
        chat_frame = (
            '{"type":"chat","v":1,"matchId":"demo","message":{"id":"99","matchId":"demo",'
            '"user":{"id":"u1","name":"Priya"},"text":"Six!","createdAt":"2026-12-23T00:00:00.000Z",'
            '"cursor":1}}'
        )
        await bus_a.publish_event(chat_frame)
        await conn.wait_for("chat")
        conn.disconnect()
        await task
    finally:
        await bus_a.stop()
        await bus_b.stop()
        await hub_a.stop()
        await hub_b.stop()
        await client.aclose()
