"""In-memory stand-ins for the delivery log and a WebSocket, for deterministic hub tests."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from krikbuzz.app.live.hub import MatchChannel
from krikbuzz.app.live.payload import compact


def ball_json(
    seq: int, cycle: int = 1, innings: int = 1, innings_end: str | None = None, result: Any = None
) -> str:
    return compact(
        {
            "matchId": "demo",
            "seq": seq,
            "cycle": cycle,
            "innings": innings,
            "label": f"x.{seq}",
            "inningsEnd": innings_end,
            "result": result,
        }
    )


class MemStore:
    """The `balls` table: a committed prefix keyed by seq."""

    def __init__(self, last: int = 0) -> None:
        self.rows: dict[int, str] = {}
        self.fetches = 0
        self.fail = False
        for seq in range(1, last + 1):
            self.add(seq)

    def add(self, seq: int, **fields: Any) -> str:
        self.rows[seq] = ball_json(seq, **fields)
        return self.rows[seq]

    async def max_seq(self) -> int:
        return max(self.rows, default=0)

    async def load_tail(self, limit: int) -> list[tuple[int, str]]:
        return [(s, self.rows[s]) for s in sorted(self.rows)[-limit:]]

    async def fetch_after(self, after: int, upto: int | None, limit: int) -> list[tuple[int, str]]:
        if self.fail:
            raise ConnectionError("database down")
        self.fetches += 1
        found = [s for s in sorted(self.rows) if s > after and (upto is None or s <= upto)]
        return [(s, self.rows[s]) for s in found[:limit]]


class FakeConn:
    def __init__(self, hook: Callable[[dict[str, Any]], Awaitable[None]] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.inbound: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed: tuple[int, str] | None = None
        self.hook = hook
        self.gate: asyncio.Event | None = None  # when set (and not open), sends block: a stuck peer
        self._waiters: dict[str, asyncio.Event] = {}

    async def send_text(self, data: str) -> None:
        if self.gate is not None:
            await self.gate.wait()
        message = json.loads(data)
        self.sent.append(message)
        self._waiters.setdefault(message["type"], asyncio.Event()).set()
        if self.hook is not None:
            await self.hook(message)

    async def receive_text(self) -> str | None:
        return await self.inbound.get()

    async def close(self, code: int, reason: str) -> None:
        self.closed = (code, reason)
        self.inbound.put_nowait(None)

    def disconnect(self) -> None:
        self.inbound.put_nowait(None)

    async def wait_for(self, frame_type: str, timeout: float = 3.0) -> None:
        await asyncio.wait_for(
            self._waiters.setdefault(frame_type, asyncio.Event()).wait(), timeout
        )

    def balls(self) -> list[int]:
        return [m["seq"] for m in self.sent if m["type"] == "ball"]

    def types(self) -> list[str]:
        return [m["type"] for m in self.sent]

    def of(self, frame_type: str) -> list[dict[str, Any]]:
        return [m for m in self.sent if m["type"] == frame_type]


async def until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.003)


async def commit(store: MemStore, channel: MatchChannel, seq: int, **fields: Any) -> None:
    """A delivery commits to the log and is then announced to the channel."""
    payload = store.add(seq, **fields)
    await channel.ingest(seq, payload)


async def loaded_channel(store: MemStore, **options: Any) -> MatchChannel:
    channel = MatchChannel("demo", store, **options)
    await channel.load()
    return channel
