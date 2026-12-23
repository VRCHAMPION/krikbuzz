"""Real-client WebSocket load and recovery verification for a locally running Krikbuzz Live.

Opens real WebSocket connections (no mocks) to a server you started yourself and measures,
for every (client, delivery) pair, whether and how fast the delivery arrived.

    python loadtest/ws_load.py baseline --clients 50 --deliveries 20
    python loadtest/ws_load.py recovery --clients 50 --drop 10 --gap 4
    python loadtest/ws_load.py restart  --clients 50 --restart-cmd "docker compose restart backend"

Latency = client receipt time minus the `timestamp` the server wrote into the delivery just
before committing it. Both clocks are this machine's wall clock when the server runs locally,
so no clock correction is needed (the script reports the offset it measured through
/api/freshness anyway). The server timestamp has millisecond resolution and is taken before
the commit, so the figure includes the database write and is slightly pessimistic.

Only local URLs are accepted: this tool must never be pointed at someone else's system.
"""

import argparse
import asyncio
import itertools
import json
import math
import statistics
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import websockets

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
ONE_SECOND = 1.0


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


@dataclass
class Sample:
    seq: int
    received: float  # client wall clock, seconds
    produced: float  # server timestamp in the delivery, seconds
    live: bool  # False while the server was replaying history


@dataclass
class ClientState:
    index: int
    last: int = 0  # highest sequence applied (also the `since` for the next connection)
    expected_next: int | None = None
    samples: list[Sample] = field(default_factory=list)
    duplicates: int = 0
    out_of_order: int = 0
    missing: int = 0
    connected: asyncio.Event = field(default_factory=asyncio.Event)
    replay_done: asyncio.Event = field(default_factory=asyncio.Event)
    closes: list[int | None] = field(default_factory=list)
    frame_types: dict[str, int] = field(default_factory=dict)
    live_mode: bool = False
    drop_requested: asyncio.Event = field(default_factory=asyncio.Event)


def get_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.loads(response.read())  # type: ignore[no-any-return]


async def freshness(base: str) -> tuple[dict[str, Any], float]:
    """The freshness document and the client-minus-server clock offset estimate (seconds)."""
    before = time.time()
    body = await asyncio.to_thread(get_json, f"{base}/api/freshness")
    after = time.time()
    return body, ((before + after) / 2) - epoch(body["serverTime"])


async def run_connection(url: str, st: ClientState, since: int, stop: asyncio.Event) -> None:
    """One WebSocket connection of one client; returns when it closes or is told to stop."""
    st.connected.clear()
    st.replay_done.clear()
    st.live_mode = False
    st.expected_next = since + 1
    close_code: int | None = None
    try:
        async with websockets.connect(f"{url}&since={since}", open_timeout=10, max_size=None) as ws:
            while not stop.is_set() and not st.drop_requested.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), 0.25)
                except TimeoutError:
                    continue
                received = time.time()
                message = json.loads(raw)
                kind = message["type"]
                st.frame_types[kind] = st.frame_types.get(kind, 0) + 1
                if kind == "sync":
                    st.connected.set()
                elif kind == "replay_complete":
                    st.live_mode = True
                    st.replay_done.set()
                elif kind == "ball":
                    apply_ball(st, message, received)
    except websockets.ConnectionClosed as exc:
        close_code = exc.rcvd.code if exc.rcvd else None
    except websockets.WebSocketException, OSError, TimeoutError, EOFError:
        close_code = -1  # could not connect (server restarting) or dropped without a close frame
    st.closes.append(close_code)


def apply_ball(st: ClientState, message: dict[str, Any], received: float) -> None:
    seq = message["seq"]
    expected = st.expected_next if st.expected_next is not None else seq
    if seq == st.last:
        st.duplicates += 1
        return
    if seq < st.last:
        st.out_of_order += 1
        return
    if seq > expected:
        st.missing += seq - expected
    st.samples.append(Sample(seq, received, epoch(message["timestamp"]), st.live_mode))
    st.last = seq
    st.expected_next = seq + 1


def percentile(sorted_values: list[float], p: float) -> float:
    rank = max(1, math.ceil(p / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def latency_report(latencies: list[float]) -> dict[str, Any]:
    if not latencies:
        return {"count": 0}
    ordered = sorted(latencies)
    within = sum(1 for x in ordered if x <= ONE_SECOND)
    return {
        "count": len(ordered),
        "min_ms": round(ordered[0] * 1000, 1),
        "median_ms": round(statistics.median(ordered) * 1000, 1),
        "p95_ms": round(percentile(ordered, 95) * 1000, 1),
        "p99_ms": round(percentile(ordered, 99) * 1000, 1),
        "max_ms": round(ordered[-1] * 1000, 1),
        "within_1s_pct": round(100 * within / len(ordered), 3),
        "over_1s_count": len(ordered) - within,
    }


def commit_gaps(clients: list[ClientState], first: int, last: int) -> dict[str, Any]:
    produced: dict[int, float] = {}
    for st in clients:
        for s in st.samples:
            produced.setdefault(s.seq, s.produced)
    seqs = [s for s in range(first, last + 1) if s in produced]
    gaps = [produced[b] - produced[a] for a, b in itertools.pairwise(seqs) if b == a + 1]
    if not gaps:
        return {}
    return {
        "min_s": round(min(gaps), 3),
        "mean_s": round(statistics.mean(gaps), 3),
        "max_s": round(max(gaps), 3),
        "intervals": len(gaps),
        "over_3s": sum(1 for g in gaps if g > 3.0),
    }


async def start_clients(
    url: str, count: int, since: int, stop: asyncio.Event
) -> tuple[list[ClientState], list[asyncio.Task[None]]]:
    clients = [ClientState(i, last=since) for i in range(count)]
    tasks = [asyncio.create_task(run_connection(url, c, since, stop)) for c in clients]
    return clients, tasks


async def wait_all(events: list[asyncio.Event], timeout: float, what: str) -> None:
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in events)), timeout)
    except TimeoutError:
        done = sum(e.is_set() for e in events)
        raise SystemExit(
            f"timeout waiting for {what}: {done}/{len(events)} clients ready"
        ) from None


async def baseline(args: argparse.Namespace) -> dict[str, Any]:
    base, ws_url = args.base_url.rstrip("/"), ws_endpoint(args)
    state, offset = await freshness(base)
    stop = asyncio.Event()
    clients, tasks = await start_clients(ws_url, args.clients, state["latestSeq"], stop)
    await wait_all([c.replay_done for c in clients], 20, "WebSocket handshake and sync")
    start_seq = max(c.last for c in clients) + 1
    window = range(start_seq, start_seq + args.deliveries)
    print(
        f"{args.clients} clients synchronized at seq {start_seq - 1}; measuring {window}",
        flush=True,
    )
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline and min(c.last for c in clients) < window[-1]:
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.3)  # let stragglers finish
    stop.set()
    await asyncio.gather(*tasks)

    pairs = [(c, s) for c in clients for s in c.samples if s.seq in window and s.live]
    latencies = [s.received - s.produced for _, s in pairs]
    expected = args.clients * args.deliveries
    return {
        "scenario": "baseline",
        "connected_clients": sum(1 for c in clients if c.frame_types.get("sync")),
        "clock_offset_ms_client_minus_server_via_http": round(offset * 1000, 1),
        "expected_delivery_client_pairs": expected,
        "received_pairs": len(pairs),
        "missing_deliveries": expected - len(pairs),
        "duplicate_deliveries": sum(c.duplicates for c in clients),
        "out_of_order_deliveries": sum(c.out_of_order for c in clients),
        "sequence_gaps_observed": sum(c.missing for c in clients),
        "live_latency": latency_report(latencies),
        "commit_intervals": commit_gaps(clients, window[0], window[-1]),
        "heartbeats_per_client": round(
            statistics.mean(c.frame_types.get("heartbeat", 0) for c in clients), 1
        ),
        "unexpected_closes": sum(
            1 for c in clients for code in c.closes if code not in (None, 1000)
        ),
    }


def verify_contiguous(st: ClientState, first: int, last: int) -> bool:
    return [s.seq for s in st.samples if first <= s.seq <= last] == list(range(first, last + 1))


async def recovery(args: argparse.Namespace) -> dict[str, Any]:
    base, ws_url = args.base_url.rstrip("/"), ws_endpoint(args)
    state, _ = await freshness(base)
    stop = asyncio.Event()
    clients, tasks = await start_clients(ws_url, args.clients, state["latestSeq"], stop)
    await wait_all([c.replay_done for c in clients], 20, "initial sync")
    origin = max(c.last for c in clients)
    droppers, steady = clients[: args.drop], clients[args.drop :]

    await wait_seq(clients, origin + 2, args.timeout)  # everyone live for a couple of deliveries
    for c in droppers:
        c.drop_requested.set()
    await asyncio.gather(*tasks[: args.drop])
    dropped_at = {c.index: c.last for c in droppers}
    print(f"dropped {len(droppers)} clients at seq {sorted(set(dropped_at.values()))}", flush=True)

    target = max(dropped_at.values()) + args.gap
    await wait_seq(steady, target, args.timeout)  # the simulator keeps going without them
    print(
        f"stream advanced to {target}; reconnecting dropped clients with their own last seq",
        flush=True,
    )

    reconnect_started = time.time()
    for c in droppers:
        c.drop_requested.clear()
    reconnect_tasks = [
        asyncio.create_task(run_connection(ws_url, c, dropped_at[c.index], stop)) for c in droppers
    ]
    await wait_all([c.replay_done for c in droppers], 20, "recovery replay")
    after = max(c.last for c in droppers)
    await wait_seq(clients, after + 2, args.timeout)  # then live deliveries keep flowing
    stop.set()
    await asyncio.gather(*tasks[args.drop :], *reconnect_tasks)

    final = min(c.last for c in clients)
    recovered_ok = all(verify_contiguous(c, dropped_at[c.index] + 1, final) for c in droppers)
    steady_ok = all(verify_contiguous(c, origin + 1, final) for c in steady)
    replay = [s.received - s.produced for c in droppers for s in c.samples if not s.live]
    live_after = [
        s.received - s.produced
        for c in droppers
        for s in c.samples
        if s.live and s.produced > reconnect_started
    ]
    return {
        "scenario": "recovery",
        "clients": args.clients,
        "dropped_and_reconnected": len(droppers),
        "dropped_at_seq": sorted(set(dropped_at.values())),
        "stream_position_at_reconnect": target,
        "final_common_seq": final,
        "recovered_clients_contiguous_and_complete": recovered_ok,
        "unaffected_clients_contiguous_and_complete": steady_ok,
        "unaffected_clients_reconnects": sum(len(c.closes) - 1 for c in steady),
        "duplicates": sum(c.duplicates for c in clients),
        "out_of_order": sum(c.out_of_order for c in clients),
        "replay_latency_note": "replayed deliveries are old by design; this is NOT live latency",
        "replay_age": latency_report(replay),
        "live_latency_after_recovery": latency_report(live_after),
        "live_latency_unaffected_clients": latency_report(
            [
                s.received - s.produced
                for c in steady
                for s in c.samples
                if s.seq > origin and s.live
            ]
        ),
    }


async def wait_seq(clients: list[ClientState], seq: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while min(c.last for c in clients) < seq:
        if time.monotonic() > deadline:
            raise SystemExit(f"timeout waiting for seq {seq}")
        await asyncio.sleep(0.1)


async def restart(args: argparse.Namespace) -> dict[str, Any]:
    """Clients reconnect on their own (bounded backoff) after the backend is restarted."""
    base, ws_url = args.base_url.rstrip("/"), ws_endpoint(args)
    state, _ = await freshness(base)
    stop = asyncio.Event()
    clients = [ClientState(i, last=state["latestSeq"]) for i in range(args.clients)]

    async def keep_alive(st: ClientState) -> None:
        attempt = 0
        while not stop.is_set():
            started = time.monotonic()
            await run_connection(ws_url, st, st.last, stop)
            attempt = 0 if time.monotonic() - started > 10 else attempt + 1
            await asyncio.sleep(min(3.0, 0.25 * 2**attempt))  # bounded backoff

    tasks = [asyncio.create_task(keep_alive(c)) for c in clients]
    await wait_all([c.replay_done for c in clients], 20, "initial sync")
    origin = max(c.last for c in clients)
    await wait_seq(clients, origin + 2, args.timeout)
    print(f"running: {args.restart_cmd}", flush=True)
    started = time.time()
    proc = await asyncio.create_subprocess_shell(
        args.restart_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    await proc.wait()
    restarted_after = time.time() - started
    before = max(c.last for c in clients)
    await wait_seq(clients, before + 4, args.timeout)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    final = min(c.last for c in clients)
    return {
        "scenario": "restart",
        "clients": args.clients,
        "restart_command_seconds": round(restarted_after, 1),
        "seq_at_restart": before,
        "final_common_seq": final,
        "all_clients_contiguous_from_start": all(
            verify_contiguous(c, origin + 1, final) for c in clients
        ),
        "reconnects_per_client": round(statistics.mean(len(c.closes) - 1 for c in clients), 2),
        "close_codes_seen": sorted({str(code) for c in clients for code in c.closes}),
        "duplicates": sum(c.duplicates for c in clients),
        "out_of_order": sum(c.out_of_order for c in clients),
    }


def ws_endpoint(args: argparse.Namespace) -> str:
    parts = urlsplit(args.base_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}/ws?matchId={args.match_id}"


def verdict(report: dict[str, Any]) -> bool:
    if report["scenario"] == "baseline":
        return (
            report["missing_deliveries"] == 0
            and report["duplicate_deliveries"] == 0
            and report["out_of_order_deliveries"] == 0
            and report["live_latency"].get("over_1s_count", 1) == 0
        )
    if report["scenario"] == "recovery":
        return bool(
            report["recovered_clients_contiguous_and_complete"]
            and report["unaffected_clients_contiguous_and_complete"]
            and report["unaffected_clients_reconnects"] == 0
            and report["duplicates"] == 0
            and report["out_of_order"] == 0
        )
    return bool(report["all_clients_contiguous_from_start"] and report["duplicates"] == 0)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("scenario", choices=["baseline", "recovery", "restart"])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--match-id", default="demo")
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--deliveries", type=int, default=20, help="measured deliveries (baseline)")
    parser.add_argument("--drop", type=int, default=10, help="clients to disconnect (recovery)")
    parser.add_argument("--gap", type=int, default=4, help="deliveries to miss (recovery)")
    parser.add_argument("--timeout", type=float, default=180.0, help="seconds to wait for progress")
    parser.add_argument("--restart-cmd", default="docker compose restart backend")
    parser.add_argument("--output", help="also write the JSON report to this file")
    args = parser.parse_args()

    host = urlsplit(args.base_url).hostname or ""
    if host not in LOCAL_HOSTS:
        print(f"refusing to load-test {host!r}: only local servers are allowed", file=sys.stderr)
        return 2
    runner = {"baseline": baseline, "recovery": recovery, "restart": restart}[args.scenario]
    report = asyncio.run(runner(args))
    report["passed"] = verdict(report)
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
