"""Web Push subscription management, authoritative event enqueuing, and leader worker."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.service import DeliveryContext
from krikbuzz.domain.cricket.stats import player_name
from krikbuzz.errors import AppError
from krikbuzz.infra.db import live as live_db
from krikbuzz.infra.db import push as push_db
from krikbuzz.infra.push.security import (
    MAX_KEY_LEN,
    InvalidPushEndpoint,
    endpoint_hash,
    redact_endpoint,
    validate_push_endpoint,
)
from krikbuzz.infra.push.sender import DisabledPushSender, PushSender, PushTarget, WebPushSender

log = logging.getLogger(__name__)

# Conservative defaults (BONUS-001): wickets & match results on once user opts in.
DEFAULT_PUSH_PREFS: dict[str, bool] = {
    "wickets": True,
    "milestones": False,
    "inningsEnd": False,
    "matchResult": True,
    "newMatch": False,
    "quietMode": False,
    "currentMatchOnly": True,
}


@dataclass(frozen=True, slots=True)
class PushPreferences:
    wickets: bool = True
    milestones: bool = False
    innings_end: bool = False
    match_result: bool = True
    new_match: bool = False
    quiet_mode: bool = False
    current_match_only: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {
            "wickets": self.wickets,
            "milestones": self.milestones,
            "inningsEnd": self.innings_end,
            "matchResult": self.match_result,
            "newMatch": self.new_match,
            "quietMode": self.quiet_mode,
            "currentMatchOnly": self.current_match_only,
        }

    @classmethod
    def from_raw(cls, raw: dict[str, Any] | None) -> PushPreferences:
        d = raw or {}
        return cls(
            wickets=bool(d.get("wickets", True)),
            milestones=bool(d.get("milestones", False)),
            innings_end=bool(d.get("inningsEnd", False)),
            match_result=bool(d.get("matchResult", True)),
            new_match=bool(d.get("newMatch", False)),
            quiet_mode=bool(d.get("quietMode", False)),
            current_match_only=bool(d.get("currentMatchOnly", True)),
        )


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _serialize_sub(row: push_db.PushSubscriptionRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "matchId": row.match_id,
        "prefs": row.prefs,
        "active": row.active,
        "endpointRef": row.endpoint_hash[:12],
    }


def _check_ownership(
    row: push_db.PushSubscriptionRow,
    *,
    user_id: uuid.UUID | None,
    device_token: str | None,
) -> None:
    if row.user_id is not None:
        if user_id is None or row.user_id != user_id:
            raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)
        return
    if not device_token:
        raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)
    if not hmac.compare_digest(_hash_token(device_token), row.device_token_hash):
        raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)


def _player_display_name(raw: object, fallback: str = "Batter") -> str:
    """Safely extract a human-readable player name from dict, string, or legacy values."""
    if isinstance(raw, dict):
        name = raw.get("name")
        if isinstance(name, str) and name.strip():
            return _safe_label(name, fallback)
        return fallback
    if isinstance(raw, str):
        return _safe_label(raw, fallback)
    return fallback


def _safe_label(raw: str, fallback: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        return fallback
    low = cleaned.lower()
    if low in ("[object object]", "undefined", "null", "none"):
        return fallback
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return fallback
    return cleaned


def _extract_events(ctx: DeliveryContext) -> list[tuple[str, str, str, dict[str, Any]]]:
    """Derive authoritative notification events strictly from the committed delivery payload.

    Returns list of `(event_key, event_type, pref_key, notification_payload)`.
    """
    events: list[tuple[str, str, str, dict[str, Any]]] = []
    match_id = live_db.PUBLIC_ID
    payload = ctx.payload
    score = payload.get("scoreAfter") or {}
    runs = int(score.get("runs", 0))
    wkts = int(score.get("wickets", 0))
    team_raw = payload.get("battingTeamCode")
    team_code = (
        _safe_label(team_raw, "Batting team") if isinstance(team_raw, str) else "Batting team"
    )
    team_label = team_code
    if ctx.state is not None:
        try:
            inn = ctx.state.innings[ctx.innings - 1]
            team_label = _safe_label(ctx.state.setup.team(inn.batting_team_id).name, team_code)
        except Exception:
            team_label = team_code

    if ctx.cycle_no > 1 and ctx.innings == 1 and ctx.over_no == 1 and ctx.ball_in_over == 1:
        events.append(
            (
                f"{match_id}:{ctx.cycle_no}:new_match",
                "new_match",
                "newMatch",
                {
                    "title": f"Match {ctx.cycle_no} underway",
                    "body": f"{team_label} batting first ({runs}/{wkts}).",
                    "tag": f"kb-{ctx.cycle_no}-new",
                    "url": f"/?cycle={ctx.cycle_no}",
                    "cycle": ctx.cycle_no,
                    "seq": ctx.seq,
                    "eventType": "new_match",
                },
            )
        )

    wicket = payload.get("wicket")
    if isinstance(wicket, dict):
        out_name = _player_display_name(wicket.get("playerOut"), "Batter")
        kind = _safe_label(str(wicket.get("kind") or "out").replace("_", " "), "out")
        title = f"Wicket! {out_name} is out"
        body = f"{out_name} ({kind}). {team_label} {runs}/{wkts}."
        events.append(
            (
                f"{match_id}:{ctx.cycle_no}:{ctx.seq}:wicket",
                "wicket",
                "wickets",
                {
                    "title": title,
                    "body": body.strip(),
                    "tag": f"kb-{ctx.cycle_no}-{ctx.seq}-wkt",
                    "url": f"/?cycle={ctx.cycle_no}&seq={ctx.seq}",
                    "cycle": ctx.cycle_no,
                    "seq": ctx.seq,
                    "eventType": "wicket",
                },
            )
        )

    # Batter 50 / 100 and Bowler 3w / 5w milestones derived strictly from authoritative state.
    if ctx.state is not None:
        try:
            inn = ctx.state.innings[ctx.innings - 1]
            striker_id = payload.get("batterId") or payload.get("strikerId")
            bat_runs = int(payload.get("runsBat", 0))
            if striker_id and bat_runs > 0:
                bline = next((b for b in inn.batters if b.player_id == striker_id), None)
                if bline is not None:
                    before = bline.runs - bat_runs
                    for ms, label in ((100, "Century"), (50, "Half-century")):
                        if before < ms <= bline.runs:
                            bname = player_name(ctx.state, str(striker_id))
                            events.append(
                                (
                                    f"{match_id}:{ctx.cycle_no}:{ctx.seq}:bat{ms}:{striker_id}",
                                    "milestone",
                                    "milestones",
                                    {
                                        "title": f"{label}! {bname}",
                                        "body": (
                                            f"{bname} reaches {bline.runs} ({bline.balls} balls)."
                                        ),
                                        "tag": f"kb-{ctx.cycle_no}-bat{ms}-{striker_id}",
                                        "url": f"/?cycle={ctx.cycle_no}&seq={ctx.seq}",
                                        "cycle": ctx.cycle_no,
                                        "seq": ctx.seq,
                                        "eventType": "milestone",
                                    },
                                )
                            )
                            break
            if isinstance(wicket, dict) and str(wicket.get("kind") or "") != "run_out":
                bw_id = payload.get("bowlerId")
                if bw_id:
                    bw = next((x for x in inn.bowlers if x.player_id == bw_id), None)
                    if bw is not None and bw.wickets in (3, 5):
                        bwname = player_name(ctx.state, str(bw_id))
                        events.append(
                            (
                                f"{match_id}:{ctx.cycle_no}:{ctx.seq}:bw{bw.wickets}:{bw_id}",
                                "milestone",
                                "milestones",
                                {
                                    "title": f"{bw.wickets} wickets! {bwname}",
                                    "body": f"{bwname} now has {bw.wickets}/{bw.runs}.",
                                    "tag": f"kb-{ctx.cycle_no}-bw{bw.wickets}-{bw_id}",
                                    "url": f"/?cycle={ctx.cycle_no}&seq={ctx.seq}",
                                    "cycle": ctx.cycle_no,
                                    "seq": ctx.seq,
                                    "eventType": "milestone",
                                },
                            )
                        )
        except Exception:
            log.debug("push_milestone_derive_skipped", exc_info=True)

    if ctx.innings_ended and ctx.innings_completed in (1, 2) and not ctx.cycle_completed:
        events.append(
            (
                f"{match_id}:{ctx.cycle_no}:inn{ctx.innings_completed}:end",
                "innings_end",
                "inningsEnd",
                {
                    "title": f"Innings {ctx.innings_completed} complete",
                    "body": f"{team_label} finished on {runs}/{wkts}.",
                    "tag": f"kb-{ctx.cycle_no}-inn{ctx.innings_completed}-end",
                    "url": f"/?cycle={ctx.cycle_no}&tab=scorecard",
                    "cycle": ctx.cycle_no,
                    "seq": ctx.seq,
                    "eventType": "innings_end",
                },
            )
        )

    if ctx.cycle_completed:
        res_text = "Match finished."
        if ctx.state is not None:
            from krikbuzz.domain.cricket.stats import result_text

            res_text = result_text(ctx.state) or res_text
        events.append(
            (
                f"{match_id}:{ctx.cycle_no}:match:result",
                "match_result",
                "matchResult",
                {
                    "title": f"Match {ctx.cycle_no} result",
                    "body": res_text,
                    "tag": f"kb-{ctx.cycle_no}-result",
                    "url": f"/?cycle={ctx.cycle_no}",
                    "cycle": ctx.cycle_no,
                    "seq": ctx.seq,
                    "eventType": "match_result",
                },
            )
        )
    return events


async def enqueue_push_on_delivery(ctx: DeliveryContext) -> None:
    """Delivery hook: enqueue deduplicated notification rows inside the ending delivery tx."""
    events = _extract_events(ctx)
    if not events:
        return
    for event_key, event_type, pref_key, notif_payload in events:
        await push_db.enqueue_event_for_subscribers(
            ctx.tx,
            event_key=event_key,
            match_id=live_db.PUBLIC_ID,
            cycle_no=ctx.cycle_no,
            seq=ctx.seq,
            event_type=event_type,
            pref_key=pref_key,
            payload=notif_payload,
        )


class PushService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        enabled: bool,
        vapid_public_key: str,
        vapid_private_key: str,
        vapid_subject: str,
    ) -> None:
        self._sessions = sessions
        self.enabled = bool(enabled and vapid_public_key and vapid_private_key and vapid_subject)
        self.public_key = vapid_public_key if self.enabled else ""

    def config_payload(self) -> dict[str, Any]:
        # NEVER expose private key or subject in public API responses.
        return {
            "enabled": self.enabled,
            "publicKey": self.public_key if self.enabled else None,
            "defaults": DEFAULT_PUSH_PREFS,
        }

    async def subscribe(
        self,
        *,
        match_id: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        prefs: dict[str, Any] | None,
        user_id: uuid.UUID | None,
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        try:
            clean_endpoint = validate_push_endpoint(endpoint, resolve_dns=False)
        except InvalidPushEndpoint as exc:
            raise AppError(str(exc), code="INVALID_PUSH_ENDPOINT", status_code=400) from exc

        p256_clean = p256dh.strip()
        auth_clean = auth.strip()
        if not (16 <= len(p256_clean) <= MAX_KEY_LEN and 8 <= len(auth_clean) <= MAX_KEY_LEN):
            raise AppError(
                "Push subscription keys are invalid",
                code="VALIDATION_ERROR",
                status_code=400,
            )

        clean_prefs = PushPreferences.from_raw(prefs).to_dict()
        device_token = secrets.token_urlsafe(32)
        ep_h = endpoint_hash(clean_endpoint)
        sub_id = uuid.uuid4()

        async with self._sessions() as session, session.begin():
            row = await push_db.upsert_subscription(
                session,
                sub_id=sub_id,
                user_id=user_id,
                device_token_hash=_hash_token(device_token),
                endpoint=clean_endpoint,
                ep_hash=ep_h,
                p256dh=p256_clean,
                auth=auth_clean,
                match_id=match_id,
                prefs=clean_prefs,
            )
        log.info(
            "push_subscribed",
            extra={
                "endpoint": redact_endpoint(clean_endpoint),
                "authenticated": user_id is not None,
            },
        )
        return {
            "subscription": _serialize_sub(row),
            "deviceToken": device_token if user_id is None else None,
        }

    async def update_prefs(
        self,
        *,
        sub_id: uuid.UUID,
        prefs: dict[str, Any],
        user_id: uuid.UUID | None,
        device_token: str | None,
    ) -> dict[str, Any]:
        clean_prefs = PushPreferences.from_raw(prefs).to_dict()
        async with self._sessions() as session, session.begin():
            existing = await push_db.get_subscription(session, sub_id)
            if existing is None:
                raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)
            _check_ownership(existing, user_id=user_id, device_token=device_token)
            updated = await push_db.update_preferences(session, sub_id=sub_id, prefs=clean_prefs)
            if updated is None:
                raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)
        return {"subscription": _serialize_sub(updated)}

    async def unsubscribe(
        self,
        *,
        sub_id: uuid.UUID,
        user_id: uuid.UUID | None,
        device_token: str | None,
    ) -> None:
        async with self._sessions() as session, session.begin():
            existing = await push_db.get_subscription(session, sub_id)
            if existing is None:
                raise AppError("Subscription not found", code="NOT_FOUND", status_code=404)
            _check_ownership(existing, user_id=user_id, device_token=device_token)
            await push_db.delete_subscription(session, sub_id)

    async def unsubscribe_all_for_user(self, user_id: uuid.UUID) -> int:
        async with self._sessions() as session, session.begin():
            return await push_db.delete_user_subscriptions(session, user_id)


class PushWorker:
    """Leader-owned worker sending queued Web Push notifications outside DB locks."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        enabled: bool,
        sender: PushSender | None = None,
        vapid_private_key: str = "",
        vapid_subject: str = "",
        max_attempts: int = 3,
    ) -> None:
        self._sessions = sessions
        self._enabled = enabled
        self._max_attempts = max(1, min(max_attempts, 5))
        if sender is not None:
            self._sender: PushSender = sender
        elif enabled and vapid_private_key and vapid_subject:
            self._sender = WebPushSender(
                vapid_private_key=vapid_private_key,
                vapid_subject=vapid_subject,
            )
        else:
            self._sender = DisabledPushSender()
        self._wake = asyncio.Event()
        self.sent_count = 0
        self.expired_count = 0
        self.failed_count = 0

    def wake(self) -> None:
        if self._enabled:
            self._wake.set()

    def metrics(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "sent": self.sent_count,
            "expired": self.expired_count,
            "failed": self.failed_count,
        }

    async def run(self) -> None:
        if not self._enabled:
            # Park cheaply with zero DB polling when PUSH_ENABLED=false.
            await asyncio.Event().wait()
            return
        while True:
            try:
                processed = await self.step_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("push_worker_error", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(2.0)
                continue
            if not processed:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=2.0)

    async def step_once(self) -> int:
        if not self._enabled:
            return 0
        async with self._sessions() as session, session.begin():
            jobs = await push_db.claim_deliveries(session, limit=16)
        if not jobs:
            return 0
        for job in jobs:
            target = PushTarget(
                subscription_id=str(job.subscription_id),
                endpoint=job.endpoint,
                p256dh=job.p256dh,
                auth=job.auth,
            )
            result = await self._sender.send(target, job.payload)
            async with self._sessions() as session, session.begin():
                if result.outcome == "sent":
                    await push_db.mark_sent(
                        session,
                        event_key=job.event_key,
                        subscription_id=job.subscription_id,
                        claim_token=job.claim_token,
                    )
                    self.sent_count += 1
                elif result.outcome == "expired":
                    await push_db.mark_expired_and_delete_subscription(
                        session,
                        event_key=job.event_key,
                        subscription_id=job.subscription_id,
                        claim_token=job.claim_token,
                        error_code=result.error_code or "expired",
                    )
                    self.expired_count += 1
                elif result.outcome == "transient_error" and job.attempts < self._max_attempts:
                    await push_db.mark_failed_or_retry(
                        session,
                        event_key=job.event_key,
                        subscription_id=job.subscription_id,
                        claim_token=job.claim_token,
                        error_code=result.error_code or "transient",
                        retry_delay_s=5.0 * job.attempts,
                    )
                else:
                    await push_db.mark_failed_or_retry(
                        session,
                        event_key=job.event_key,
                        subscription_id=job.subscription_id,
                        claim_token=job.claim_token,
                        error_code=result.error_code or result.outcome,
                        retry_delay_s=None,
                    )
                    self.failed_count += 1
        return len(jobs)

    async def cleanup_expired(self) -> list[tuple[int, str]]:
        async with self._sessions() as session, session.begin():
            await push_db.cleanup_old_deliveries(session, retention_hours=24)
        return []
