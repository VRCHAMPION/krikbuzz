"""Background machinery of one application instance: hub, event bus and the simulator.

Every instance runs the hub (fan-out). Exactly one instance at a time holds the simulator
lease and generates automatic deliveries; the others wait and take over when it expires.
"""

import asyncio
import logging
import os
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.bus import EventBus, LocalBus
from krikbuzz.app.live.hub import BallStore, Hub
from krikbuzz.app.live.payload import compact
from krikbuzz.app.live.service import (
    LeadershipLost,
    Lease,
    LiveService,
    MatchChange,
    StreamNotReady,
    TickResult,
    is_domain_failure,
)
from krikbuzz.config import Settings
from krikbuzz.infra.db.live import PUBLIC_ID, PgBallStore

log = logging.getLogger(__name__)

TRANSIENT = (OperationalError, InterfaceError, DBAPIError, OSError, TimeoutError)


def new_instance_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class LiveRuntime:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        bus: EventBus | None = None,
        store: BallStore | None = None,
        instance_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.instance_id = instance_id or new_instance_id()
        self.service = LiveService(sessions, settings, self.instance_id)
        self.hub = Hub(
            store or PgBallStore(sessions),
            tail_poll_s=settings.tail_poll_ms / 1000,
            heartbeat_s=settings.ws_heartbeat_s,
            ring_size=settings.ws_ring_size,
            queue_size=settings.ws_queue_size,
            pending_max=settings.ws_pending_max,
            chunk=settings.replay_chunk,
            send_timeout_s=settings.ws_send_timeout_s,
            replay_concurrency=settings.replay_concurrency,
            max_inbound_bytes=settings.ws_max_inbound_bytes,
        )
        self.bus: EventBus = bus or LocalBus()
        self.history_slots = asyncio.Semaphore(settings.history_concurrency)
        # Leader-only periodic recovery hooks (e.g. overdue prediction reconciliation).
        self.maintenance_hooks: list[Callable[[], Awaitable[list[tuple[int, str]]]]] = []
        # Leader-only asynchronous background workers (e.g. micro-batched AI commentary).
        self.leader_tasks: list[Callable[[], Coroutine[Any, Any, None]]] = []
        self.on_ball_published: list[Callable[[], None]] = []
        self.lease: Lease | None = None
        self.leadership_changes = 0
        self.ticks = 0
        self.tick_failures = 0
        self.last_tick_gap_s: float | None = None
        self.max_tick_gap_s = 0.0
        self._last_tick_at: float | None = None
        self._bootstrap_task: asyncio.Task[None] | None = None
        self._supervisor_task: asyncio.Task[None] | None = None
        self._inflight: asyncio.Task[TickResult] | None = None
        self._stopping = False
        self._snap: tuple[tuple[int, int | None], float, dict[str, Any], bytes] | None = None
        self._snap_lock = asyncio.Lock()

    # --- lifecycle --------------------------------------------------------------------------

    @property
    def ready(self) -> bool:
        return self.hub.ready

    def start(self) -> None:
        self._bootstrap_task = asyncio.create_task(self._bootstrap(), name="live-bootstrap")

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._bootstrap_task, self._supervisor_task):
            if task:
                task.cancel()
        await asyncio.gather(
            *(t for t in (self._bootstrap_task, self._supervisor_task) if t),
            return_exceptions=True,
        )
        if self._inflight and not self._inflight.done():  # let a delivery already in flight commit
            await asyncio.wait({self._inflight}, timeout=5.0)
        await self.bus.stop()
        await self.hub.stop()

    async def _bootstrap(self) -> None:
        while True:
            try:
                await self.service.initialize()
                await self.hub.start()
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("live_bootstrap_retry", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(1.0)
        channel = self.hub.channels[PUBLIC_ID]
        await self.bus.start(channel.ingest, self._on_remote_event, self._catch_up)
        if self.settings.simulator_enabled:
            self._supervisor_task = asyncio.create_task(self._supervise(), name="live-supervisor")

    async def _on_remote_event(self, frame: str) -> None:
        self.hub.channels[PUBLIC_ID].ingest_event(frame)

    async def _catch_up(self) -> None:
        await self.hub.channels[PUBLIC_ID].poll_once()

    # --- publishing (after commit only) -----------------------------------------------------

    async def publish_outbox_frames(self, outbox: list[tuple[int, str]]) -> None:
        channel = self.hub.channels[PUBLIC_ID]
        for _, frame in outbox:
            channel.ingest_event(frame)
            await self.bus.publish_event(frame)
        try:
            await self.service.publish_outbox([i for i, _ in outbox])
        except TRANSIENT as exc:
            log.warning("outbox_mark_failed", extra={"error_type": type(exc).__name__})

    async def publish_tick(self, result: TickResult) -> None:
        channel = self.hub.channels[PUBLIC_ID]
        await channel.ingest(result.seq, result.payload_text)
        await self.bus.publish_ball(result.seq, result.payload_text)
        if result.outbox:
            await self.publish_outbox_frames(result.outbox)
        for cb in self.on_ball_published:
            cb()

    async def publish_change(self, change: MatchChange) -> None:
        channel = self.hub.channels[PUBLIC_ID]
        for _, frame in change.outbox:
            channel.ingest_event(frame)
            await self.bus.publish_event(frame)
        try:
            await self.service.publish_outbox([i for i, _ in change.outbox])
        except TRANSIENT as exc:
            log.warning("outbox_mark_failed", extra={"error_type": type(exc).__name__})

    # --- administrator commands -------------------------------------------------------------

    async def manual_step(self, actor: uuid.UUID | None) -> TickResult:
        result = await self.service.tick(actor=actor)
        await self.publish_tick(result)
        return result

    async def new_match(self, actor: uuid.UUID | None, reason: str = "admin") -> MatchChange:
        change = await self.service.new_match(actor=actor, reason=reason)
        await self.publish_change(change)
        return change

    # --- leader election and the simulator loop ---------------------------------------------

    async def _supervise(self) -> None:
        previous_epoch: int | None = None
        while True:
            try:
                lease = await self.service.acquire_lease()
                if lease is None:
                    await asyncio.sleep(self.settings.lease_renew_s)
                    continue
                self.lease = lease
                self.leadership_changes += 1
                log.info(
                    "leader_acquired",
                    extra={
                        "epoch": lease.epoch,
                        "takeover": previous_epoch is not None and lease.epoch != previous_epoch,
                    },
                )
                previous_epoch = lease.epoch
                try:
                    await self._lead(lease)
                finally:
                    self.lease = None
                    self.leadership_changes += 1
                    await self._release(lease)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("supervisor_error", extra={"error_type": type(exc).__name__})
            await asyncio.sleep(min(self.settings.lease_renew_s, 1.0))

    async def _release(self, lease: Lease) -> None:
        try:
            await asyncio.wait_for(self.service.release_lease(lease), 3.0)
        except Exception as exc:
            log.warning("lease_release_failed", extra={"error_type": type(exc).__name__})

    async def _lead(self, lease: Lease) -> None:
        loss_reason = "unknown"
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self._renew_loop(lease))
                group.create_task(self._simulate_loop(lease))
                group.create_task(self._outbox_loop())
                if self.maintenance_hooks:
                    group.create_task(self._maintenance_loop())
                for runner in self.leader_tasks:
                    group.create_task(runner())
        except* LeadershipLost as exc_group:
            reasons = [str(e) for e in exc_group.exceptions if str(e)]
            loss_reason = reasons[0] if reasons else "lease_expired_or_taken"
            log.warning(
                "leadership_lost",
                extra={"epoch": lease.epoch, "reason": loss_reason},
            )

    async def _renew_loop(self, lease: Lease) -> None:
        failing_since: float | None = None
        last_error_logged_at: float | None = None
        delay_threshold_s = self.settings.lease_renew_s * 1.5
        log_interval_s = max(self.settings.lease_ttl_s * 0.5, 2.0)
        while True:
            await asyncio.sleep(self.settings.lease_renew_s)
            started = time.monotonic()
            try:
                renewed = await self.service.renew_lease(lease)
            except TRANSIENT as exc:
                now = time.monotonic()
                failing_since = failing_since or now
                failing_for = now - failing_since
                if last_error_logged_at is None or now - last_error_logged_at >= log_interval_s:
                    log.warning(
                        "lease_renew_failed",
                        extra={
                            "epoch": lease.epoch,
                            "error_type": type(exc).__name__,
                            "failing_for_ms": int(failing_for * 1000),
                        },
                    )
                    last_error_logged_at = now
                if failing_for > self.settings.lease_ttl_s * 0.8:
                    raise LeadershipLost("renew_timeout_threshold") from None
                continue
            elapsed = time.monotonic() - started
            if not renewed:
                log.warning(
                    "lease_expired_or_replaced",
                    extra={"epoch": lease.epoch, "elapsed_ms": int(elapsed * 1000)},
                )
                raise LeadershipLost("lease_expired_or_replaced")
            if elapsed > delay_threshold_s:
                log.warning(
                    "lease_renew_delayed",
                    extra={"epoch": lease.epoch, "elapsed_ms": int(elapsed * 1000)},
                )
            if failing_since is not None:
                log.info(
                    "lease_renew_recovered",
                    extra={
                        "epoch": lease.epoch,
                        "recovered_after_ms": int((time.monotonic() - failing_since) * 1000),
                    },
                )
            failing_since = None
            last_error_logged_at = None

    async def _simulate_loop(self, lease: Lease) -> None:
        interval, age = await self.service.interval_and_age()
        # After a restart, wait out only what is left of the interval: never a burst to catch up.
        due = time.monotonic() + (max(0.0, interval - age) if age is not None else 0.0)
        while True:
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            try:
                self._inflight = asyncio.create_task(self.service.tick(lease=lease))
                result = await asyncio.shield(self._inflight)
            except LeadershipLost:
                raise
            except TRANSIENT as exc:
                self.tick_failures += 1
                log.warning("tick_failed", extra={"error_type": type(exc).__name__})
                due = time.monotonic() + 0.5
                continue
            except StreamNotReady:
                due = time.monotonic() + 0.5
                continue
            except Exception as exc:
                if not is_domain_failure(exc):
                    raise
                log.error("invariant_violation", extra={"detail": str(exc)})
                await self.new_match(None, reason="invariant_violation")
                due = time.monotonic()
                continue
            now = time.monotonic()
            if self._last_tick_at is not None:
                self.last_tick_gap_s = now - self._last_tick_at
                self.max_tick_gap_s = max(self.max_tick_gap_s, self.last_tick_gap_s)
            self._last_tick_at = now
            self.ticks += 1
            await self.publish_tick(result)
            # Fixed-rate schedule (no drift from the work done per tick); if we are late, tick
            # once now and carry on at the normal pace instead of bursting.
            due += result.interval_s
            if due < time.monotonic():
                due = time.monotonic()

    async def _outbox_loop(self) -> None:
        channel = self.hub.channels[PUBLIC_ID]
        while True:
            await asyncio.sleep(2.0)
            try:
                for frame in await self.service.relay_stale_outbox(2.0):
                    channel.ingest_event(frame)
                    await self.bus.publish_event(frame)
            except TRANSIENT as exc:
                log.warning("outbox_relay_failed", extra={"error_type": type(exc).__name__})

    async def _maintenance_loop(self) -> None:
        channel = self.hub.channels[PUBLIC_ID]
        while True:
            await asyncio.sleep(60.0)
            for hook in self.maintenance_hooks:
                try:
                    outbox = await hook()
                    if outbox:
                        for _, frame in outbox:
                            channel.ingest_event(frame)
                            await self.bus.publish_event(frame)
                        await self.service.publish_outbox([i for i, _ in outbox])
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("maintenance_hook_failed", extra={"error_type": type(exc).__name__})

    # --- cached snapshot --------------------------------------------------------------------

    async def snapshot(self) -> tuple[dict[str, Any], bytes]:
        """The current snapshot and its serialized bytes. Rebuilt when the channel moves to a
        new delivery or cycle (or after one second, as a guard against a missed notification);
        every visitor in between is served the same bytes."""
        channel = self.hub.channels[PUBLIC_ID]
        key = (channel.last_seq, channel.cycle)
        cached = self._snap
        if cached and cached[0] == key and time.monotonic() - cached[1] < 1.0:
            return cached[2], cached[3]
        async with self._snap_lock:
            cached = self._snap
            if cached and cached[0] == key and time.monotonic() - cached[1] < 1.0:
                return cached[2], cached[3]
            data = await self.service.snapshot()
            raw = compact(data).encode()
            self._snap = (key, time.monotonic(), data, raw)
            return data, raw

    # --- introspection ----------------------------------------------------------------------

    def metrics(self) -> dict[str, object]:
        channel = self.hub.channels[PUBLIC_ID]
        return {
            "instance": self.instance_id,
            "isLeader": self.lease is not None,
            "epoch": self.lease.epoch if self.lease else None,
            "leadershipChanges": self.leadership_changes,
            "ticks": self.ticks,
            "tickFailures": self.tick_failures,
            "lastTickGapMs": None
            if self.last_tick_gap_s is None
            else int(self.last_tick_gap_s * 1000),
            "maxTickGapMs": int(self.max_tick_gap_s * 1000),
            "subscribers": len(channel.subscribers),
            "queuedEvents": channel.queued_events(),
            "channelCycle": channel.cycle,
            "channelLatestSeq": channel.last_seq,
            "pollFailures": self.hub.poll_failures,
            "hub": dict(channel.stats),
            "busConnected": self.bus.connected,
            "bus": self.bus.metrics(),
        }
