"""The public WebSocket: /ws?matchId=demo&since=<seq>. Read-only and anonymous."""

import logging
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from krikbuzz.app.live.hub import CLOSE_BAD_REQUEST, CLOSE_UNKNOWN_MATCH
from krikbuzz.app.live.payload import control_frame
from krikbuzz.app.live.runtime import LiveRuntime

log = logging.getLogger(__name__)
router = APIRouter()

_SINCE = re.compile(r"^[0-9]{1,18}$")
CLOSE_TRY_LATER = 1013


class StarletteConnection:
    """Adapts a Starlette WebSocket to the hub's small `Connection` interface."""

    def __init__(self, websocket: WebSocket) -> None:
        self._ws = websocket

    async def send_text(self, data: str) -> None:
        await self._ws.send_text(data)

    async def receive_text(self) -> str | None:
        try:
            message = await self._ws.receive()
        except WebSocketDisconnect, RuntimeError:
            return None
        if message["type"] == "websocket.disconnect":
            return None
        return str(message.get("text") or (message.get("bytes") or b"").decode(errors="replace"))

    async def close(self, code: int, reason: str) -> None:
        await self._ws.close(code=code, reason=reason)


def origin_allowed(websocket: WebSocket, allowed: list[str]) -> bool:
    """Browsers always send Origin; other clients usually send none. A present Origin must be
    an explicitly allowed one or the site's own host. The socket carries no credentials, so
    this only stops other web pages from using visitors' browsers as relays."""
    origin = websocket.headers.get("origin")
    if origin is None:
        return True
    if origin in allowed:
        return True
    host = websocket.headers.get("host")
    return bool(host) and urlsplit(origin).netloc == host


@router.websocket("/ws")
async def live_socket(websocket: WebSocket) -> None:
    app = websocket.app
    if not origin_allowed(websocket, app.state.settings.cors_allowed_origins):
        await websocket.close(code=1008)  # rejected during the handshake
        return
    await websocket.accept()
    live: LiveRuntime | None = getattr(app.state, "live", None)
    query = websocket.query_params
    match_id = query.get("matchId")
    since_raw = query.get("since")

    async def reject(code: int, error: str, detail: str) -> None:
        try:
            await websocket.send_text(control_frame("error", code=error, detail=detail))
            await websocket.close(code=code, reason=detail[:100])
        except WebSocketDisconnect, RuntimeError:
            pass

    if since_raw is not None and not _SINCE.match(since_raw):
        await reject(CLOSE_BAD_REQUEST, "BAD_REQUEST", "since must be a non-negative integer")
        return
    if match_id is None or match_id == "":
        await reject(CLOSE_BAD_REQUEST, "BAD_REQUEST", "matchId is required")
        return
    channel = live.hub.channel(match_id) if live is not None and live.ready else None
    if live is None or not live.ready:
        await reject(CLOSE_TRY_LATER, "NOT_READY", "The live match is starting")
        return
    if channel is None:
        await reject(CLOSE_UNKNOWN_MATCH, "UNKNOWN_MATCH", "Unknown match")
        return
    await channel.serve(
        StarletteConnection(websocket), None if since_raw is None else int(since_raw)
    )
