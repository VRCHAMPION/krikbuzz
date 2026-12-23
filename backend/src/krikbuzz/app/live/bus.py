"""Event bus between application instances.

The bus only makes delivery *faster*. It is never the source of truth: every instance also
polls the `balls` table, so a lost or late message is recovered from PostgreSQL.

* `LocalBus` does nothing: the publisher has already handed the delivery to its own hub, and
  single-instance mode needs no other path.
* `RedisBus` uses Redis Pub/Sub, so other instances learn of a commit in milliseconds
  instead of waiting for their next poll.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

from redis.asyncio import Redis

log = logging.getLogger(__name__)

BallHandler = Callable[[int, str], Awaitable[None]]
EventHandler = Callable[[str], Awaitable[None]]
UpHandler = Callable[[], Awaitable[None]]


class EventBus(Protocol):
    connected: bool

    async def start(
        self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler
    ) -> None: ...
    async def publish_ball(self, seq: int, payload_text: str) -> None: ...
    async def publish_event(self, frame: str) -> None: ...
    async def stop(self) -> None: ...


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


class RedisBus:
    """Pub/Sub fan-out. Failures are logged and swallowed: reconciliation covers them."""

    def __init__(self, redis: Redis, instance_id: str, topic: str = "krikbuzz:demo") -> None:
        self._redis = redis
        self._instance = instance_id
        self._balls = f"{topic}:ball"
        self._events = f"{topic}:event"
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    async def start(self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler) -> None:
        self._task = asyncio.create_task(self._listen(on_ball, on_event, on_up), name="redis-bus")

    async def stop(self) -> None:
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
            log.warning("redis_publish_failed", extra={"error_type": type(exc).__name__})

    async def _listen(self, on_ball: BallHandler, on_event: EventHandler, on_up: UpHandler) -> None:
        delay = 0.5
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe(self._balls, self._events)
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
                raise
            except Exception as exc:
                self.connected = False
                log.warning("redis_bus_down", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5.0)

    async def _dispatch(
        self, message: dict[str, object], on_ball: BallHandler, on_event: EventHandler
    ) -> None:
        raw = message["data"]
        text = raw.decode() if isinstance(raw, bytes) else str(raw)
        origin, _, rest = text.partition("\n")
        if origin == self._instance:
            return  # our own publication; we ingested it locally
        channel = message["channel"]
        name = channel.decode() if isinstance(channel, bytes) else str(channel)
        if name == self._balls:
            seq_text, _, payload_text = rest.partition("\n")
            await on_ball(int(seq_text), payload_text)
        else:
            await on_event(rest)
