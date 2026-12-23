"""A real uvicorn server on an ephemeral port, for HTTP and WebSocket tests over real sockets."""

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import uvicorn
import websockets
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.main import create_app
from tests.auth.helpers import FAST_HASHING, PASSWORD, bearer, login, set_user, signup
from tests.conftest import TEST_JWT_SECRET, make_settings


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class Server:
    app: FastAPI
    runtime: LiveRuntime
    base: str
    http: httpx.AsyncClient

    @property
    def ws(self) -> str:
        return self.base.replace("http://", "ws://") + "/ws"

    def connect(self, query: str = "matchId=demo&since=0", **kwargs: Any) -> Any:
        kwargs.setdefault("open_timeout", 5)
        return websockets.connect(f"{self.ws}?{query}", **kwargs)

    async def step(self, count: int = 1) -> list[int]:
        """Commit deliveries through the same path as an administrator's manual step."""
        return [(await self.runtime.manual_step(None)).seq for _ in range(count)]


async def wait_ready(runtime: LiveRuntime, timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not runtime.ready:
            await asyncio.sleep(0.02)


@contextlib.asynccontextmanager
async def running_server(database_url: str, **overrides: object) -> AsyncIterator[Server]:
    settings = make_settings(
        database_url=database_url,
        jwt_secret=TEST_JWT_SECRET,
        live_enabled=True,
        simulator_enabled=False,  # tests drive deliveries explicitly unless they opt in
        ws_heartbeat_s=0.3,
        tail_poll_ms=250,
        cors_allowed_origins=["http://localhost:5173"],
        **{**FAST_HASHING, **overrides},
    )
    app = create_app(settings)
    port = free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
        ws_per_message_deflate=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(10):
            while not server.started:
                await asyncio.sleep(0.02)
        runtime: LiveRuntime = app.state.live
        await wait_ready(runtime)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            yield Server(app, runtime, f"http://127.0.0.1:{port}", client)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)


async def admin_headers(server: Server, engine: AsyncEngine) -> dict[str, str]:
    response = await signup(server.http, email="admin@example.com", name="Admin")
    assert response.status_code == 201, response.text
    await set_user(engine, response.json()["user"]["id"], role="admin")
    logged = await login(server.http, email="admin@example.com", password=PASSWORD)
    return bearer(logged.json()["token"])


async def fan_headers(server: Server) -> dict[str, str]:
    response = await signup(server.http, email="fan@example.com")
    assert response.status_code == 201, response.text
    return bearer(response.json()["token"])


async def recv_json(ws: Any, timeout: float = 5.0) -> dict[str, Any]:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))  # type: ignore[no-any-return]


async def collect(ws: Any, until_type: str, timeout: float = 8.0) -> list[dict[str, Any]]:
    """Read frames until one of `until_type` arrives (inclusive)."""
    frames: list[dict[str, Any]] = []
    async with asyncio.timeout(timeout):
        while True:
            frame = await recv_json(ws, timeout)
            frames.append(frame)
            if frame["type"] == until_type:
                return frames
