"""Shared fixtures for chat, moderation, rate-limit, and realtime tests."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from krikbuzz.app.chat.moderation import ModerationService
from krikbuzz.infra.llm.base import LLMResponse
from tests.auth.helpers import bearer, signup
from tests.live.conftest import live_database, live_engine, service, sessions  # noqa: F401
from tests.live.server import Server


@dataclass
class RecordedCall:
    system_prompt: str
    user_payload: str
    schema_name: str
    max_tokens: int
    temperature: float
    timeout_s: float


@dataclass
class FakeLLMProvider:
    """Deterministic controllable LLM provider for automated tests ONLY."""

    name: str = "fake_llm"
    model: str = "fake-moderation-v1"
    responses: list[dict[str, Any] | Exception] = field(default_factory=list)
    default: dict[str, Any] = field(
        default_factory=lambda: {"decision": "allow", "category": "none", "confidence": 0.99}
    )
    delay_s: float = 0.0
    per_text_delay: dict[str, float] = field(default_factory=dict)
    calls: list[RecordedCall] = field(default_factory=list)
    closed: bool = False

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
        temperature: float,
        timeout_s: float,
    ) -> LLMResponse:
        self.calls.append(
            RecordedCall(
                system_prompt=system_prompt,
                user_payload=user_payload,
                schema_name=schema_name,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout_s=timeout_s,
            )
        )
        parsed = json.loads(user_payload)
        msg_text = str(parsed.get("message", ""))
        delay = self.per_text_delay.get(msg_text, self.delay_s)
        if delay > 0:
            await asyncio.sleep(delay)
        if self.responses:
            nxt = self.responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return LLMResponse(data=nxt, provider=self.name, model=self.model, latency_ms=12)
        return LLMResponse(
            data=dict(self.default), provider=self.name, model=self.model, latency_ms=8
        )

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider()


@pytest.fixture
def fake_moderation(fake_llm: FakeLLMProvider) -> ModerationService:
    return ModerationService(fake_llm, timeout_s=4.0, max_tokens=64, max_retries=1)


def install_moderation(server: Server, moderation: ModerationService) -> None:
    """Replace the running test server's moderation service without restarting uvicorn."""
    server.app.state.moderation = moderation
    server.app.state.chat._moderation = moderation


async def create_fan(server: Server, email: str, name: str = "Fan") -> tuple[dict[str, str], str]:
    resp = await signup(server.http, email=email, name=name)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return bearer(data["token"]), str(data["user"]["id"])


async def count_chat_rows(server: Server, *, status: str | None = None) -> int:
    async with server.app.state.session_factory() as session:
        if status is None:
            val = await session.scalar(text("SELECT COUNT(*) FROM chat_messages"))
        else:
            val = await session.scalar(
                text("SELECT COUNT(*) FROM chat_messages WHERE status = :st"),
                {"st": status},
            )
    return int(val or 0)


def json_transport(status_code: int, body: Any) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(body, (dict, list)):
            return httpx.Response(status_code, json=body)
        return httpx.Response(status_code, text=str(body))

    return httpx.MockTransport(handler)
