"""Per-instance WebSocket hub: ordered live fan-out and gap-free replay-to-live handover.

Design 11 and 12. The properties this module maintains:

* The channel emits deliveries `1, 2, 3, ...` strictly contiguously. A notification that
  skips ahead first fills the gap from the database; a duplicate is dropped.
* Each connection has its own bounded queue and its own writer. Broadcasting is one
  `put_nowait` per connection and never waits, so a slow client cannot delay the others.
  A client that cannot keep up is closed (code 4408) and recovers with `since`.
* A connecting client is registered *before* the replay boundary H is read, with no `await`
  between the two steps. Everything up to H is replayed; everything after H lands in the
  client's pending list and is drained in order. The switch to live mode happens in one
  synchronous block, so no delivery can fall between draining and going live.
"""

import asyncio
import contextlib
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from krikbuzz.app.live.payload import ball_frame, control_frame, iso, transition_frames

log = logging.getLogger(__name__)

CLOSE_BAD_REQUEST = 4400
CLOSE_UNKNOWN_MATCH = 4404
CLOSE_SLOW_CONSUMER = 4408
CLOSE_RESTART = 1012


class BallStore(Protocol):
    """The delivery log, as the hub needs it."""

    async def max_seq(self) -> int: ...
    async def load_tail(self, limit: int) -> list[tuple[int, str]]: ...
    async def fetch_after(
        self, after: int, upto: int | None, limit: int
    ) -> list[tuple[int, str]]: ...


class Connection(Protocol):
    """What the hub needs from a WebSocket (adapted from Starlette in the API layer)."""

    async def send_text(self, data: str) -> None: ...
    async def receive_text(self) -> str | None:
        """Next inbound text frame; None once the peer has gone."""
        ...

    async def close(self, code: int, reason: str) -> None: ...


class ClientGone(Exception):
    pass


class Subscriber:
    """One connection's view of the channel. All methods here are synchronous and cheap."""

    def __init__(self, queue_size: int, pending_max: int) -> None:
        self.mode: Literal["replaying", "live", "closed"] = "replaying"
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=queue_size)
        self.pending: list[tuple[int, str]] = []
        self.pending_overflow = False
        self.last_enqueued = 0
        self.pending_max = pending_max
        self.close_reason: tuple[int, str] | None = None
        self.closed = asyncio.Event()

    def offer(self, seq: int, frame: str) -> None:
        if self.mode == "replaying":
            if len(self.pending) < self.pending_max:
                self.pending.append((seq, frame))
            else:
                self.pending_overflow = True  # dropped here; the drain refetches from the database
        elif self.mode == "live":
            if seq <= self.last_enqueued:
                return
            try:
                self.queue.put_nowait(frame)
            except asyncio.QueueFull:
                self.close(CLOSE_SLOW_CONSUMER, "slow consumer")
                return
            self.last_enqueued = seq

    def offer_control(self, frame: str) -> None:
        if self.mode != "live":
            return  # a replaying client reads these facts from the deliveries it receives
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            self.close(CLOSE_SLOW_CONSUMER, "slow consumer")

    def close(self, code: int, reason: str) -> None:
        if self.close_reason is None:
            self.close_reason = (code, reason)
        self.mode = "closed"
        self.closed.set()


class MatchChannel:
    def __init__(
        self,
        public_id: str,
        store: BallStore,
        *,
        ring_size: int = 2048,
        queue_size: int = 200,
        pending_max: int = 1000,
        chunk: int = 500,
        send_timeout_s: float = 5.0,
        replay_concurrency: int = 4,
        max_inbound_bytes: int = 1024,
    ) -> None:
        self.public_id = public_id
        self.store = store
        self.last_seq = 0
        self.cycle: int | None = None
        self.cycle_start_seq: int | None = None
        self.ring: deque[tuple[int, str]] = deque(maxlen=ring_size)
        self.subscribers: set[Subscriber] = set()
        self.ready = False
        self._ring_size = ring_size
        self._queue_size = queue_size
        self._pending_max = pending_max
        self._chunk = chunk
        self._send_timeout = send_timeout_s
        self._replay_slots = asyncio.Semaphore(replay_concurrency)
        self._max_inbound = max_inbound_bytes
        self._lock = asyncio.Lock()
        self._seen_events: OrderedDict[str, None] = OrderedDict()
        self.stats = {
            "emitted": 0,
            "duplicates": 0,
            "gap_fills": 0,
            "slow_closed": 0,
            "reconciliations": 0,
            "cycle_syncs": 0,
            "event_duplicates": 0,
        }

    # --- loading and ingest -----------------------------------------------------------------

    async def load(self) -> None:
        """Start from the database: the last `ring_size` deliveries and their latest seq."""
        async with self._lock:
            tail = await self.store.load_tail(self._ring_size)
            self.ring.clear()
            self.last_seq = 0
            for seq, payload_text in tail:
                self._remember(seq, payload_text)
            if not tail:
                self.last_seq = await self.store.max_seq()
            self.ready = True

    def _remember(self, seq: int, payload_text: str) -> tuple[str, dict[str, Any]]:
        ball: dict[str, Any] = json.loads(payload_text)
        frame = ball_frame(payload_text)
        self.ring.append((seq, frame))
        self.last_seq = seq
        if ball["cycle"] != self.cycle:
            self.cycle, self.cycle_start_seq = ball["cycle"], seq
        return frame, ball

    async def ingest(self, seq: int, payload_text: str | None = None) -> None:
        """Accept a notification that delivery `seq` is committed (any order, any repeats)."""
        async with self._lock:
            if seq <= self.last_seq:
                self.stats["duplicates"] += 1
                return
            if seq > self.last_seq + 1:
                self.stats["gap_fills"] += 1
                async for s, p in self._fetch_range(self.last_seq, seq - 1):
                    self._emit(s, p)
                if self.last_seq != seq - 1:  # the log is a committed prefix, so this is a bug
                    log.error("gap_not_filled", extra={"expected": seq - 1, "got": self.last_seq})
                    return
            if payload_text is None:
                rows = await self.store.fetch_after(seq - 1, seq, 1)
                if not rows:
                    return
                payload_text = rows[0][1]
            self._emit(seq, payload_text)

    def _emit(self, seq: int, payload_text: str) -> None:
        """Synchronous on purpose: no other task can run between ring update and fan-out."""
        if seq != self.last_seq + 1:
            return
        frame, ball = self._remember(seq, payload_text)
        self.stats["emitted"] += 1
        extras = transition_frames(ball)
        for sub in tuple(self.subscribers):
            sub.offer(seq, frame)
            for extra in extras:
                sub.offer_control(extra)
        for extra in extras:
            self._track_transition(extra)

    def _track_transition(self, frame: str) -> None:
        try:
            event: dict[str, Any] = json.loads(frame)
        except ValueError:
            return
        if not isinstance(event, dict) or event.get("event") != "cycle_started":
            return
        raw_cycle = event.get("cycle")
        if isinstance(raw_cycle, int) and (self.cycle is None or raw_cycle > self.cycle):
            self.cycle, self.cycle_start_seq = raw_cycle, self.last_seq + 1

    def ingest_event(self, frame: str) -> None:
        """A non-delivery event (for example `match_transition`, `chat`, or `commentary`)."""
        try:
            parsed = json.loads(frame)
        except ValueError:
            return
        if not isinstance(parsed, dict):
            return
        ev_type = parsed.get("type")
        if ev_type == "match_transition" and parsed.get("event") == "cycle_started":
            raw_cycle = parsed.get("cycle")
            if isinstance(raw_cycle, int) and self.cycle is not None and raw_cycle < self.cycle:
                self.stats["event_duplicates"] += 1
                return
        if ev_type != "heartbeat":
            if frame in self._seen_events:
                self.stats["event_duplicates"] += 1
                self._seen_events.move_to_end(frame)
                return
            self._seen_events[frame] = None
            while len(self._seen_events) > 512:
                self._seen_events.popitem(last=False)
        self._track_transition(frame)
        for sub in tuple(self.subscribers):
            sub.offer_control(frame)

    async def poll_once(self) -> int:
        """Reconciliation: pick up committed balls and same-sequence cycle transitions missed."""
        rows = await self.store.fetch_after(self.last_seq, None, self._chunk)
        for seq, payload_text in rows:
            await self.ingest(seq, payload_text)
        if rows:
            self.stats["reconciliations"] += len(rows)
        cycle_lookup = getattr(self.store, "current_cycle", None)
        if cycle_lookup is not None:
            info = await cycle_lookup()
            if info is not None:
                cycle_no, first_seq = info
                if self.cycle is None:
                    self.cycle, self.cycle_start_seq = cycle_no, first_seq
                elif cycle_no > self.cycle:
                    self.stats["cycle_syncs"] += 1
                    frame = control_frame(
                        "match_transition",
                        event="cycle_started",
                        cycle=cycle_no,
                        innings=1,
                        ballSeq=None,
                        result=None,
                    )
                    self.ingest_event(frame)
        return len(rows)

    def queued_events(self) -> int:
        return sum(sub.queue.qsize() for sub in self.subscribers)

    async def _fetch_range(self, after: int, upto: int) -> AsyncIterator[tuple[int, str]]:
        cursor = after
        while cursor < upto:
            rows = await self.store.fetch_after(cursor, upto, self._chunk)
            if not rows:
                return
            for row in rows:
                yield row
            cursor = rows[-1][0]

    def heartbeat(self) -> None:
        frame = control_frame(
            "heartbeat", latestSeq=self.last_seq, serverTime=iso(datetime.now(UTC))
        )
        for sub in tuple(self.subscribers):
            sub.offer_control(frame)

    def close_all(self, code: int, reason: str) -> None:
        for sub in tuple(self.subscribers):
            sub.close(code, reason)

    # --- one connection ---------------------------------------------------------------------

    async def _send(self, conn: Connection, data: str) -> None:
        try:
            await asyncio.wait_for(conn.send_text(data), self._send_timeout)
        except (TimeoutError, OSError, RuntimeError) as exc:
            raise ClientGone from exc
        except Exception as exc:  # websocket library specific disconnect errors
            raise ClientGone from exc

    def _frame(self, payload_text: str) -> str:
        return ball_frame(payload_text)

    async def serve(self, conn: Connection, since: int | None) -> None:
        """Run one client from `since` to disconnect. Returns when the connection ends."""
        sub = Subscriber(self._queue_size, self._pending_max)
        self.subscribers.add(sub)  # registration ...
        high = self.last_seq  # ... and the replay boundary, with no await in between
        try:
            ahead = False
            if since is not None and since > high:
                ahead = since > await self.store.max_seq()
            await self._send(
                conn,
                control_frame(
                    "sync",
                    matchId=self.public_id,
                    latestSeq=high,
                    cycle=self.cycle,
                    cycleStartSeq=self.cycle_start_seq,
                    sinceAhead=ahead,
                    serverTime=iso(datetime.now(UTC)),
                ),
            )
            last = high if since is None or ahead else since
            first = last + 1
            count = 0
            if last < high:
                async for seq, frame in self._replay(last, high):
                    await self._send(conn, frame)
                    last, count = seq, count + 1
            while True:
                if sub.closed.is_set():
                    raise ClientGone
                if sub.pending_overflow:
                    sub.pending_overflow = False
                    sub.pending.clear()
                    async for seq, payload_text in self._fetch_range(last, self.last_seq):
                        await self._send(conn, self._frame(payload_text))
                        last, count = seq, count + 1
                    continue
                batch, sub.pending = sub.pending, []
                for seq, frame in batch:
                    if seq <= last:
                        continue  # already sent during replay
                    if seq > last + 1:
                        async for s, p in self._fetch_range(last, seq - 1):
                            await self._send(conn, self._frame(p))
                            last, count = s, count + 1
                    await self._send(conn, frame)
                    last, count = seq, count + 1
                if not sub.pending and not sub.pending_overflow:
                    # No await from this check to the end of the block: nothing can slip between
                    # "pending is empty" and "mode is live".
                    sub.mode = "live"
                    sub.last_enqueued = last
                    sub.queue.put_nowait(
                        control_frame(
                            "replay_complete",
                            fromSeq=first if count else None,
                            toSeq=last if count else None,
                            count=count,
                        )
                    )
                    break
            await self._run_live(conn, sub)
        except ClientGone:
            pass
        finally:
            sub.close(1000, "")
            self.subscribers.discard(sub)
            await self._close_connection(conn, sub)

    async def _replay(self, since: int, high: int) -> AsyncIterator[tuple[int, str]]:
        """Frames for since < seq <= high: from memory if the ring still covers them."""
        ring = self.ring
        if ring and ring[0][0] <= since + 1:
            for seq, frame in [item for item in ring if since < item[0] <= high]:
                yield seq, frame
            return
        async with self._replay_slots:
            async for seq, payload_text in self._fetch_range(since, high):
                yield seq, self._frame(payload_text)

    async def _run_live(self, conn: Connection, sub: Subscriber) -> None:
        writer = asyncio.create_task(self._writer(conn, sub))
        reader = asyncio.create_task(self._reader(conn, sub))
        closer = asyncio.create_task(sub.closed.wait())
        try:
            await asyncio.wait({writer, reader, closer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (writer, reader, closer):
                task.cancel()
            await asyncio.gather(writer, reader, closer, return_exceptions=True)

    async def _close_connection(self, conn: Connection, sub: Subscriber) -> None:
        reason = sub.close_reason
        if reason is None or reason[0] == 1000:
            return
        if reason[0] == CLOSE_SLOW_CONSUMER:
            self.stats["slow_closed"] += 1
        with contextlib.suppress(Exception):  # the peer may already be gone
            await asyncio.wait_for(conn.close(*reason), 2.0)

    async def _writer(self, conn: Connection, sub: Subscriber) -> None:
        # The only task that writes to the socket once the connection is live.
        while True:
            frame = await sub.queue.get()
            try:
                await asyncio.wait_for(conn.send_text(frame), self._send_timeout)
            except TimeoutError:
                sub.close(CLOSE_SLOW_CONSUMER, "slow consumer")
                return
            except Exception:
                sub.close(1000, "")
                return

    async def _reader(self, conn: Connection, sub: Subscriber) -> None:
        # Client messages carry no meaning (read-only protocol); oversize ones end the session.
        while True:
            message = await conn.receive_text()
            if message is None:
                sub.close(1000, "")
                return
            if len(message.encode()) > self._max_inbound:
                sub.close(1009, "message too large")
                return


class Hub:
    """All channels of one application instance (currently the single `demo` match)."""

    def __init__(
        self,
        store: BallStore,
        *,
        public_ids: tuple[str, ...] = ("demo",),
        tail_poll_s: float = 0.3,
        heartbeat_s: float = 5.0,
        **channel_options: Any,
    ) -> None:
        self.channels = {pid: MatchChannel(pid, store, **channel_options) for pid in public_ids}
        self._tail_poll_s = tail_poll_s
        self._heartbeat_s = heartbeat_s
        self._tasks: list[asyncio.Task[None]] = []
        self.poll_failures = 0
        self.last_poll_ok_at: float | None = None

    @property
    def ready(self) -> bool:
        return all(c.ready for c in self.channels.values())

    async def start(self) -> None:
        for channel in self.channels.values():
            await channel.load()
        self._tasks = [
            asyncio.create_task(self._poll_loop(), name="hub-tail-poll"),
            asyncio.create_task(self._heartbeat_loop(), name="hub-heartbeat"),
        ]

    async def _poll_loop(self) -> None:
        # Strictly sequential: a slow query delays the next poll instead of piling up.
        while True:
            await asyncio.sleep(self._tail_poll_s)
            for channel in self.channels.values():
                try:
                    await channel.poll_once()
                    self.last_poll_ok_at = time.monotonic()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.poll_failures += 1
                    log.warning("tail_poll_failed", extra={"error_type": type(exc).__name__})

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_s)
            for channel in self.channels.values():
                channel.heartbeat()

    async def stop(self, code: int = CLOSE_RESTART, reason: str = "restart") -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        for channel in self.channels.values():
            channel.close_all(code, reason)
        # Give each connection handler a moment to send its close frame and unwind.
        for _ in range(50):
            if not any(c.subscribers for c in self.channels.values()):
                break
            await asyncio.sleep(0.05)

    def channel(self, public_id: str) -> MatchChannel | None:
        return self.channels.get(public_id)

    def subscriber_count(self) -> int:
        return sum(len(c.subscribers) for c in self.channels.values())
