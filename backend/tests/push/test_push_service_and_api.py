"""Tests for Phase 15 Web Push: migration 0009, SSRF validation, ownership, dedup, retries."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.conftest import run_alembic
from tests.live.server import running_server

from krikbuzz.app.live.service import LiveService
from krikbuzz.app.push import PushService, PushWorker, enqueue_push_on_delivery
from krikbuzz.infra.db import push as push_db
from krikbuzz.infra.push.security import (
    InvalidPushEndpoint,
    redact_endpoint,
    validate_push_endpoint,
)
from krikbuzz.infra.push.sender import PushSendResult, PushTarget

pytestmark = pytest.mark.db

VALID_FCM = "https://fcm.googleapis.com/fcm/send/synthetic-test-endpoint-123456"
VALID_MOZ = "https://updates.push.services.mozilla.com/wpush/v2/synthetic-test-654321"
VALID_APPLE = "https://web.push.apple.com/synthetic-test-999999"
SYNTH_P256 = "B" + "A" * 86
SYNTH_AUTH = "C" * 22


class _FakePushSender:
    def __init__(self, outcomes: list[PushSendResult]) -> None:
        self._outcomes = list(outcomes)
        self.sent: list[tuple[PushTarget, dict[str, Any]]] = []

    async def send(self, target: PushTarget, payload: dict[str, Any]) -> PushSendResult:
        self.sent.append((target, payload))
        if self._outcomes:
            return self._outcomes.pop(0)
        return PushSendResult(outcome="sent", status_code=201)


def test_endpoint_validation_blocks_ssrf_and_redacts_secrets() -> None:
    assert validate_push_endpoint(VALID_FCM) == VALID_FCM
    assert validate_push_endpoint(VALID_MOZ) == VALID_MOZ
    assert validate_push_endpoint(VALID_APPLE) == VALID_APPLE

    for bad in (
        "http://fcm.googleapis.com/fcm/send/insecure",
        "https://127.0.0.1/push",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://192.168.1.1/push",
        "https://evil.example.com/push",
        "https://user:pass@fcm.googleapis.com/fcm/send/abc",
        "https://fcm.googleapis.com:8443/fcm/send/abc",
        "https://fcm.googleapis.com/fcm/send/bad\nline",
        "https://not-push.fcm.googleapis.com/x",
        "file:///etc/passwd",
    ):
        with pytest.raises(InvalidPushEndpoint):
            validate_push_endpoint(bad)

    red = redact_endpoint(VALID_FCM)
    assert red.startswith("sha256:")
    assert "synthetic-test-endpoint" not in red


async def test_migration_0009_upgrade_downgrade_and_reupgrade(live_database: str) -> None:
    await run_alembic(command.downgrade, live_database, "0008_innings_summaries")
    await run_alembic(command.upgrade, live_database, "head")
    await run_alembic(command.downgrade, live_database, "0008_innings_summaries")
    await run_alembic(command.upgrade, live_database, "head")


async def test_push_dedup_concurrent_workers_expiry_and_retries(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    svc = PushService(
        sessions,
        enabled=True,
        vapid_public_key="pub-key-test",
        vapid_private_key="priv-key-test",
        vapid_subject="mailto:ops@example.test",
    )
    sub_a = await svc.subscribe(
        match_id="demo",
        endpoint=VALID_FCM,
        p256dh=SYNTH_P256,
        auth=SYNTH_AUTH,
        prefs={"wickets": True, "milestones": False, "quietMode": False},
        user_id=None,
    )
    sub_b = await svc.subscribe(
        match_id="demo",
        endpoint=VALID_MOZ,
        p256dh=SYNTH_P256,
        auth=SYNTH_AUTH,
        prefs={"wickets": True, "quietMode": True},  # quiet mode must suppress!
        user_id=None,
    )
    sub_c = await svc.subscribe(
        match_id="demo",
        endpoint=VALID_APPLE,
        p256dh=SYNTH_P256,
        auth=SYNTH_AUTH,
        prefs={"wickets": True, "quietMode": False},
        user_id=None,
    )
    service.delivery_hooks.append(enqueue_push_on_delivery)

    # Tick until a real committed wicket occurs.
    found_wicket = False
    for _ in range(120):
        res = await service.tick()
        data = json.loads(res.payload_text)
        if data.get("wicket") is not None:
            found_wicket = True
            break
    assert found_wicket is True

    async with sessions() as s:
        rows = (
            (
                await s.execute(
                    text("SELECT subscription_id, event_type, status FROM push_deliveries")
                )
            )
            .mappings()
            .all()
        )
    sub_ids = {str(r["subscription_id"]) for r in rows}
    assert sub_a["subscription"]["id"] in sub_ids
    assert sub_c["subscription"]["id"] in sub_ids
    assert sub_b["subscription"]["id"] not in sub_ids  # quietMode honored!

    # Two concurrent PushWorkers racing on the queue: each event sent EXACTLY once!
    # Give sub_a -> 201 sent, sub_c -> 410 expired (deletes subscription!).
    sender = _FakePushSender(
        [
            PushSendResult(outcome="sent", status_code=201),
            PushSendResult(outcome="expired", status_code=410, error_code="http_410"),
        ]
    )
    w1 = PushWorker(sessions, enabled=True, sender=sender)
    w2 = PushWorker(sessions, enabled=True, sender=sender)
    p1, p2 = await asyncio.gather(w1.step_once(), w2.step_once())
    assert p1 + p2 == len(rows)
    assert len(sender.sent) == len(rows)

    async with sessions() as s:
        remaining = int(await s.scalar(text("SELECT count(*) FROM push_subscriptions")) or 0)
    assert remaining == 2  # sub_c removed on 410 expired!

    # Verify transient 429 retry + cleanup
    async with sessions() as s, s.begin():
        await push_db.enqueue_event_for_subscribers(
            s,
            event_key="demo:1:999:wicket",
            match_id="demo",
            cycle_no=1,
            seq=999,
            event_type="wicket",
            pref_key="wickets",
            payload={"title": "Wicket!", "body": "Test", "url": "/"},
        )
    retry_sender = _FakePushSender(
        [PushSendResult(outcome="transient_error", status_code=429, error_code="http_429")]
    )
    w3 = PushWorker(sessions, enabled=True, sender=retry_sender, max_attempts=3)
    assert await w3.step_once() == 1
    async with sessions() as s:
        st = await s.scalar(
            text("SELECT status FROM push_deliveries WHERE event_key = 'demo:1:999:wicket'")
        )
    assert st == "pending"  # scheduled for bounded retry!

    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "TRUNCATE TABLE push_deliveries, push_subscriptions, innings_summaries, "
                "predictions, leaderboard_totals, ops_events, outbox_events, ball_commentary, "
                "balls, simulator_leases, match_cycles, match_streams RESTART IDENTITY CASCADE"
            )
        )


async def test_push_http_api_ownership_and_no_private_key_exposure(live_database: str) -> None:
    async with running_server(live_database) as server:
        # Default config is disabled and NEVER exposes private keys.
        cfg = await server.http.get("/api/push/config")
        assert cfg.status_code == 200
        assert cfg.json()["enabled"] is False
        assert cfg.json()["publicKey"] is None
        assert "private" not in cfg.text.lower()

        # Malicious endpoint rejected with 400.
        bad = await server.http.post(
            "/api/push/subscriptions",
            json={
                "matchId": "demo",
                "endpoint": "https://169.254.169.254/latest/meta-data/",
                "keys": {"p256dh": SYNTH_P256, "auth": SYNTH_AUTH},
            },
        )
        assert bad.status_code == 400

        # Valid guest subscription returns one-time deviceToken; raw endpoint NOT echoed.
        ok = await server.http.post(
            "/api/push/subscriptions",
            json={
                "matchId": "demo",
                "endpoint": VALID_FCM,
                "keys": {"p256dh": SYNTH_P256, "auth": SYNTH_AUTH},
                "prefs": {"wickets": True, "milestones": False},
            },
        )
        assert ok.status_code == 201
        data = ok.json()
        assert VALID_FCM not in ok.text
        sub_id = data["subscription"]["id"]
        dev_tok = data["deviceToken"]
        assert dev_tok

        # Unauthorized update/delete rejected cleanly with 404 (no existence leak).
        unauth = await server.http.patch(
            f"/api/push/subscriptions/{sub_id}",
            json={"prefs": {"wickets": False}},
        )
        assert unauth.status_code == 404
        wrong_tok = await server.http.delete(
            f"/api/push/subscriptions/{sub_id}",
            headers={"X-Push-Device-Token": "wrong-token"},
        )
        assert wrong_tok.status_code == 404

        # Valid owner update & delete succeed.
        upd = await server.http.patch(
            f"/api/push/subscriptions/{sub_id}",
            headers={"X-Push-Device-Token": dev_tok},
            json={"prefs": {"wickets": True, "milestones": True, "quietMode": False}},
        )
        assert upd.status_code == 200 and upd.json()["subscription"]["prefs"]["milestones"] is True
        dl = await server.http.delete(
            f"/api/push/subscriptions/{sub_id}",
            headers={"X-Push-Device-Token": dev_tok},
        )
        assert dl.status_code == 204
        assert (
            await server.http.delete(
                f"/api/push/subscriptions/{uuid.uuid4()}",
                headers={"X-Push-Device-Token": dev_tok},
            )
        ).status_code == 404


def test_kb005_extract_events_formats_player_objects_and_bad_values_safely() -> None:
    from unittest.mock import MagicMock

    from krikbuzz.app.push.service import _extract_events

    cases = [
        ({"id": "p1", "name": "Dev Iyengar"}, "Dev Iyengar"),
        ("Ruan Delport", "Ruan Delport"),
        ({"id": "p2", "name": "Non Striker"}, "Non Striker"),
        (None, "Batter"),
        ("", "Batter"),
        ("[object Object]", "Batter"),
        ({"id": "missing-name"}, "Batter"),
        ("{'id': 'p1', 'name': 'Dict'}", "Batter"),
        (42, "Batter"),
    ]
    for raw_po, expected in cases:
        ctx = MagicMock()
        ctx.cycle_no = 128
        ctx.innings = 1
        ctx.over_no = 4
        ctx.ball_in_over = 2
        ctx.seq = 30010
        ctx.state = None
        ctx.innings_ended = False
        ctx.cycle_completed = False
        ctx.payload = {
            "scoreAfter": {"runs": 66, "wickets": 3},
            "battingTeamCode": "OUT",
            "wicket": {"kind": "run_out", "playerOut": raw_po},
        }
        evts = _extract_events(ctx)
        assert len(evts) == 1
        _, ev_type, _, notif = evts[0]
        assert ev_type == "wicket"
        for field in (notif["title"], notif["body"]):
            assert expected in field
            assert "[object Object]" not in field
            assert "undefined" not in field.lower()
            assert "null" not in field.lower()
            assert "{'id'" not in field
