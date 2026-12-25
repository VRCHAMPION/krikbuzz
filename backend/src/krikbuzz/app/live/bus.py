"""Event bus between application instances.

The bus only makes delivery *faster*. It is never the source of truth: every instance also
polls the `balls` table, so a lost or late message is recovered from PostgreSQL.

* `LocalBus` does nothing: the publisher has already handed the delivery to its own hub, and
  single-instance mode needs no other path.
* `RedisBus` uses Redis Pub/Sub, so other instances learn of a commit in milliseconds
  instead of waiting for their next poll.
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from redis.asyncio import Redis

log = logging.getLogger(__name__)

BallHandler = Callable[[int, str], Awaitable[None]]
EventHandler = Callable[[str], Awaitable[None]]
UpHandler = Callable[[], Awaitable[None]]

_LOG_INTERVAL_S = 10.0


class EventBus(Protocol):
    connected: bool

    async def start(
        self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler
    ) -> None: ...
    async def publish_ball(self, seq: int, payload_text: str) -> None: ...
    async def publish_event(self, frame: str) -> None: ...
    async def stop(self) -> None: ...
    def metrics(self) -> dict[str, Any]: ...


class LocalBus:
    connected = True

    async def start(self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler) -> None:
        return

    async def publish_ball(self, seq: int, payload_text: str) -> None:
        return

    async def publish_event(self, frame: str) -> None:
        return

    async def stop(self) -> None:
        return

    def metrics(self) -> dict[str, Any]:
        return {
            "mode": "local",
            "connected": True,
            "reconnects": 0,
            "publishFailures": 0,
            "malformedMessages": 0,
            "receivedBalls": 0,
            "receivedEvents": 0,
        }


class RedisBus:
    """Pub/Sub fan-out. Failures and malformed messages are contained: reconciliation covers."""

    def __init__(self, redis: Redis, instance_id: str, topic: str = "krikbuzz:demo") -> None:
        self._redis = redis
        self._instance = instance_id
        self._balls = f"{topic}:ball"
        self._events = f"{topic}:event"
        self._task: asyncio.Task[None] | None = None
        self.connected = False
        self._has_connected = False
        self.reconnects = 0
        self.publish_failures = 0
        self.malformed_messages = 0
        self.received_balls = 0
        self.received_events = 0
        self._last_log: dict[str, float] = {}

    def _log_throttled(self, event: str, *, extra: dict[str, Any] | None = None) -> None:
        now = time.monotonic()
        prev = self._last_log.get(event)
        if prev is None or now - prev >= _LOG_INTERVAL_S:
            self._last_log[event] = now
            log.warning(event, extra=extra or {})

    def metrics(self) -> dict[str, Any]:
        return {
            "mode": "redis",
            "connected": self.connected,
            "reconnects": self.reconnects,
            "publishFailures": self.publish_failures,
            "malformedMessages": self.malformed_messages,
            "receivedBalls": self.received_balls,
            "receivedEvents": self.received_events,
        }

    async def start(self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler) -> None:
        self._task = asyncio.create_task(self._listen(on_ball, on_event, on_up), name="redis-bus")

    async def stop(self) -> None:
        self.connected = False
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def publish_ball(self, seq: int, payload_text: str) -> None:
        await self._publish(self._balls, f"{self._instance}\n{seq}\n{payload_text}")

    async def publish_event(self, frame: str) -> None:
        await self._publish(self._events, f"{self._instance}\n{frame}")

    async def _publish(self, channel: str, message: str) -> None:
        try:
            await self._redis.publish(channel, message)
        except Exception as exc:
            self.publish_failures += 1
            self._log_throttled("redis_publish_failed", extra={"error_type": type(exc).__name__})

    async def _listen(self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler) -> None:
        delay = 0.5
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe(self._balls, self._events)
                    if self._has_connected:
                        self.reconnects += 1
                    self._has_connected = True
                    self.connected = True
                    delay = 0.5
                    await on_up()  # immediate catch-up poll after (re)connecting
                    while True:
                        message = await pubsub.get_message(
                            ignore_subscribe_messages=True, timeout=1.0
                        )
                        if message is None:
                            continue
                        await self._dispatch(message, on_ball, on_event)
            except asyncio.CancelledError:
                self.connected = False
                raise
            except Exception as exc:
                self.connected = False
                self._log_throttled("redis_bus_down", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5.0)

    async def _dispatch(
        self, message: dict[str, object], on_ball: BallHandler, on_event: EventHandler
    ) -> None:
        raw = message.get("data")
        if not isinstance(raw, (bytes, str)):
            self.malformed_messages += 1
            self._log_throttled("redis_malformed_message", extra={"reason": "bad_data_type"})
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        except UnicodeDecodeError:
            self.malformed_messages += 1
            self._log_throttled("redis_malformed_message", extra={"reason": "bad_utf8"})
            return
        origin, sep, rest = text.partition("\n")
        if not sep or not origin:
            self.malformed_messages += 1
            self._log_throttled("redis_malformed_message", extra={"reason": "missing_origin"})
            return
        if origin == self._instance:
            return  # our own publication; we ingested it locally
        channel = message.get("channel")
        name = (
            channel.decode("utf-8", errors="ignore") if isinstance(channel, bytes) else str(channel)
        )
        if name == self._balls:
            seq_text, bsep, payload_text = rest.partition("\n")
            if not bsep or not seq_text.isdigit():
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "bad_ball_seq"})
                return
            seq = int(seq_text)
            if seq <= 0:
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "nonpos_seq"})
                return
            try:
                parsed = json.loads(payload_text)
            except ValueError:
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "bad_ball_json"})
                return
            if not isinstance(parsed, dict) or parsed.get("seq") != seq:
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "seq_mismatch"})
                return
            self.received_balls += 1
            await on_ball(seq, payload_text)
        elif name == self._events:
            try:
                parsed_ev = json.loads(rest)
            except ValueError:
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "bad_event_json"})
                return
            if not isinstance(parsed_ev, dict) or not isinstance(parsed_ev.get("type"), str):
                self.malformed_messages += 1
                self._log_throttled("redis_malformed_message", extra={"reason": "bad_event_shape"})
                return
            self.received_events += 1
            await on_event(rest)
