"""PostgreSQL persistence for Web Push subscriptions and deduplicated delivery queue."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession


def _rowcount(res: object) -> int:
    return int(res.rowcount or 0) if isinstance(res, CursorResult) else 0


CLAIM_LEASE_S = 30
MAX_ACTIVE_SUBSCRIPTIONS_PER_MATCH = 2000


@dataclass(frozen=True, slots=True)
class PushSubscriptionRow:
    id: uuid.UUID
    user_id: uuid.UUID | None
    device_token_hash: str
    endpoint_hash: str
    match_id: str
    prefs: dict[str, Any]
    active: bool


@dataclass(frozen=True, slots=True)
class ClaimedPushDelivery:
    event_key: str
    subscription_id: uuid.UUID
    claim_token: uuid.UUID
    endpoint: str
    p256dh: str
    auth: str
    payload: dict[str, Any]
    attempts: int


async def upsert_subscription(
    session: AsyncSession,
    *,
    sub_id: uuid.UUID,
    user_id: uuid.UUID | None,
    device_token_hash: str,
    endpoint: str,
    ep_hash: str,
    p256dh: str,
    auth: str,
    match_id: str,
    prefs: dict[str, Any],
) -> PushSubscriptionRow:
    row = (
        (
            await session.execute(
                text(
                    """
                INSERT INTO push_subscriptions (
                  id, user_id, device_token_hash, endpoint, endpoint_hash,
                  p256dh, auth, match_id, prefs, active, failure_count, updated_at
                )
                VALUES (
                  :id, :user_id, :device_token_hash, :endpoint, :endpoint_hash,
                  :p256dh, :auth, :match_id, CAST(:prefs AS jsonb), true, 0, clock_timestamp()
                )
                ON CONFLICT (endpoint) DO UPDATE SET
                  user_id = EXCLUDED.user_id,
                  device_token_hash = EXCLUDED.device_token_hash,
                  endpoint_hash = EXCLUDED.endpoint_hash,
                  p256dh = EXCLUDED.p256dh,
                  auth = EXCLUDED.auth,
                  match_id = EXCLUDED.match_id,
                  prefs = EXCLUDED.prefs,
                  active = true,
                  failure_count = 0,
                  updated_at = clock_timestamp()
                RETURNING id, user_id, device_token_hash, endpoint_hash, match_id, prefs, active
                """
                ),
                {
                    "id": sub_id,
                    "user_id": user_id,
                    "device_token_hash": device_token_hash,
                    "endpoint": endpoint,
                    "endpoint_hash": ep_hash,
                    "p256dh": p256dh,
                    "auth": auth,
                    "match_id": match_id,
                    "prefs": json.dumps(prefs),
                },
            )
        )
        .mappings()
        .one()
    )
    return PushSubscriptionRow(
        id=row["id"],
        user_id=row["user_id"],
        device_token_hash=str(row["device_token_hash"]),
        endpoint_hash=str(row["endpoint_hash"]),
        match_id=str(row["match_id"]),
        prefs=dict(row["prefs"]),
        active=bool(row["active"]),
    )


async def get_subscription(session: AsyncSession, sub_id: uuid.UUID) -> PushSubscriptionRow | None:
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT id, user_id, device_token_hash, endpoint_hash, match_id, prefs, active
                FROM push_subscriptions
                WHERE id = :id
                """
                ),
                {"id": sub_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return PushSubscriptionRow(
        id=row["id"],
        user_id=row["user_id"],
        device_token_hash=str(row["device_token_hash"]),
        endpoint_hash=str(row["endpoint_hash"]),
        match_id=str(row["match_id"]),
        prefs=dict(row["prefs"]),
        active=bool(row["active"]),
    )


async def update_preferences(
    session: AsyncSession,
    *,
    sub_id: uuid.UUID,
    prefs: dict[str, Any],
) -> PushSubscriptionRow | None:
    row = (
        (
            await session.execute(
                text(
                    """
                UPDATE push_subscriptions
                SET prefs = CAST(:prefs AS jsonb), updated_at = clock_timestamp()
                WHERE id = :id
                RETURNING id, user_id, device_token_hash, endpoint_hash, match_id, prefs, active
                """
                ),
                {"id": sub_id, "prefs": json.dumps(prefs)},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return PushSubscriptionRow(
        id=row["id"],
        user_id=row["user_id"],
        device_token_hash=str(row["device_token_hash"]),
        endpoint_hash=str(row["endpoint_hash"]),
        match_id=str(row["match_id"]),
        prefs=dict(row["prefs"]),
        active=bool(row["active"]),
    )


async def delete_subscription(session: AsyncSession, sub_id: uuid.UUID) -> bool:
    res = await session.execute(
        text("DELETE FROM push_subscriptions WHERE id = :id"),
        {"id": sub_id},
    )
    return bool(_rowcount(res))


async def delete_user_subscriptions(session: AsyncSession, user_id: uuid.UUID) -> int:
    res = await session.execute(
        text("DELETE FROM push_subscriptions WHERE user_id = :uid"),
        {"uid": user_id},
    )
    return _rowcount(res)


async def enqueue_event_for_subscribers(
    session: AsyncSession,
    *,
    event_key: str,
    match_id: str,
    cycle_no: int,
    seq: int,
    event_type: str,
    pref_key: str,
    payload: dict[str, Any],
) -> int:
    """Enqueue deduplicated push delivery rows inside the committed delivery tx."""
    res = await session.execute(
        text(
            """
            INSERT INTO push_deliveries (
              event_key, subscription_id, cycle_no, seq, event_type, payload, status
            )
            SELECT
              :event_key, s.id, :cycle_no, :seq, :event_type, CAST(:payload AS jsonb), 'pending'
            FROM (
              SELECT id, prefs
              FROM push_subscriptions
              WHERE active = true AND match_id = :match_id
              ORDER BY created_at ASC
              LIMIT :cap
            ) s
            WHERE COALESCE((s.prefs ->> 'quietMode')::boolean, false) = false
              AND COALESCE((s.prefs ->> :pref_key)::boolean, false) = true
            ON CONFLICT (event_key, subscription_id) DO NOTHING
            """
        ),
        {
            "event_key": event_key,
            "match_id": match_id,
            "cycle_no": cycle_no,
            "seq": seq,
            "event_type": event_type,
            "pref_key": pref_key,
            "payload": json.dumps(payload),
            "cap": MAX_ACTIVE_SUBSCRIPTIONS_PER_MATCH,
        },
    )
    return _rowcount(res)


async def claim_deliveries(session: AsyncSession, *, limit: int = 16) -> list[ClaimedPushDelivery]:
    token = uuid.uuid4()
    rows = (
        (
            await session.execute(
                text(
                    """
                WITH due AS (
                  SELECT event_key, subscription_id
                  FROM push_deliveries
                  WHERE (
                    status = 'pending'
                    OR (
                      status = 'in_progress'
                      AND claimed_at < clock_timestamp() - make_interval(secs => :lease_s)
                    )
                  )
                    AND next_attempt_at <= clock_timestamp()
                  ORDER BY next_attempt_at ASC
                  FOR UPDATE SKIP LOCKED
                  LIMIT :lim
                )
                UPDATE push_deliveries d
                SET
                  status = 'in_progress',
                  attempts = d.attempts + 1,
                  claim_token = :tok,
                  claimed_at = clock_timestamp()
                FROM due, push_subscriptions s
                WHERE d.event_key = due.event_key
                  AND d.subscription_id = due.subscription_id
                  AND s.id = d.subscription_id
                RETURNING
                  d.event_key, d.subscription_id, d.claim_token,
                  s.endpoint, s.p256dh, s.auth, d.payload, d.attempts
                """
                ),
                {"lease_s": CLAIM_LEASE_S, "lim": max(1, min(limit, 64)), "tok": token},
            )
        )
        .mappings()
        .all()
    )
    return [
        ClaimedPushDelivery(
            event_key=str(r["event_key"]),
            subscription_id=r["subscription_id"],
            claim_token=r["claim_token"],
            endpoint=str(r["endpoint"]),
            p256dh=str(r["p256dh"]),
            auth=str(r["auth"]),
            payload=dict(r["payload"]),
            attempts=int(r["attempts"]),
        )
        for r in rows
    ]


async def mark_sent(
    session: AsyncSession,
    *,
    event_key: str,
    subscription_id: uuid.UUID,
    claim_token: uuid.UUID,
) -> None:
    res = await session.execute(
        text(
            """
            UPDATE push_deliveries
            SET status = 'sent', sent_at = clock_timestamp(), last_error = NULL
            WHERE event_key = :ek AND subscription_id = :sid AND claim_token = :tok
            """
        ),
        {"ek": event_key, "sid": subscription_id, "tok": claim_token},
    )
    if _rowcount(res):
        await session.execute(
            text(
                """
                UPDATE push_subscriptions
                SET failure_count = 0, last_success_at = clock_timestamp()
                WHERE id = :sid
                """
            ),
            {"sid": subscription_id},
        )


async def mark_expired_and_delete_subscription(
    session: AsyncSession,
    *,
    event_key: str,
    subscription_id: uuid.UUID,
    claim_token: uuid.UUID,
    error_code: str,
) -> None:
    res = await session.execute(
        text(
            """
            UPDATE push_deliveries
            SET status = 'expired', last_error = :err
            WHERE event_key = :ek AND subscription_id = :sid AND claim_token = :tok
            """
        ),
        {"ek": event_key, "sid": subscription_id, "tok": claim_token, "err": error_code[:64]},
    )
    if _rowcount(res):
        await session.execute(
            text("DELETE FROM push_subscriptions WHERE id = :sid"),
            {"sid": subscription_id},
        )


async def mark_failed_or_retry(
    session: AsyncSession,
    *,
    event_key: str,
    subscription_id: uuid.UUID,
    claim_token: uuid.UUID,
    error_code: str,
    retry_delay_s: float | None,
) -> None:
    if retry_delay_s is not None:
        await session.execute(
            text(
                """
                UPDATE push_deliveries
                SET
                  status = 'pending',
                  last_error = :err,
                  next_attempt_at = clock_timestamp() + make_interval(secs => :delay)
                WHERE event_key = :ek AND subscription_id = :sid AND claim_token = :tok
                """
            ),
            {
                "ek": event_key,
                "sid": subscription_id,
                "tok": claim_token,
                "err": error_code[:64],
                "delay": retry_delay_s,
            },
        )
    else:
        res = await session.execute(
            text(
                """
                UPDATE push_deliveries
                SET status = 'failed', last_error = :err
                WHERE event_key = :ek AND subscription_id = :sid AND claim_token = :tok
                """
            ),
            {
                "ek": event_key,
                "sid": subscription_id,
                "tok": claim_token,
                "err": error_code[:64],
            },
        )
        if _rowcount(res):
            await session.execute(
                text(
                    """
                    UPDATE push_subscriptions
                    SET failure_count = failure_count + 1
                    WHERE id = :sid
                    """
                ),
                {"sid": subscription_id},
            )


async def cleanup_old_deliveries(session: AsyncSession, *, retention_hours: int = 24) -> int:
    res = await session.execute(
        text(
            """
            DELETE FROM push_deliveries
            WHERE status IN ('sent', 'expired', 'failed')
              AND created_at < clock_timestamp() - make_interval(hours => :hrs)
            """
        ),
        {"hrs": max(1, min(retention_hours, 168))},
    )
    return _rowcount(res)
