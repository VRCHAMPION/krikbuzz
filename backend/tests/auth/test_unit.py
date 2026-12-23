"""Pure unit tests: validation, password hashing, tokens, client address."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from starlette.requests import Request

from krikbuzz.api.client_ip import client_ip, parse_networks
from krikbuzz.app.auth import validation
from krikbuzz.app.auth.passwords import PasswordService
from krikbuzz.app.auth.tokens import TokenError, TokenService
from krikbuzz.errors import AppError
from tests.auth.helpers import make_token
from tests.conftest import TEST_JWT_SECRET

# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Fan@Example.COM ", "fan@example.com"),
        ("a.b+tag@sub.example.org", "a.b+tag@sub.example.org"),
    ],
)
def test_email_is_trimmed_and_lowercased(raw: str, expected: str) -> None:
    assert validation.normalize_email(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "plain", "a@b", "a@@b.com", "a b@c.com", ".a@c.com", "a..b@c.com", "é@c.com",
     "a@exämple.com", "a@-c.com", ("x" * 65) + "@c.com", "a@" + ("b" * 250) + ".com"],
)  # fmt: skip
def test_bad_emails_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="email"):
        validation.normalize_email(raw)


def test_password_has_length_rules_only_and_is_never_altered() -> None:
    assert validation.check_password("        ") == "        "  # spaces are allowed
    assert validation.check_password("a" * 128) == "a" * 128
    assert validation.check_password("  padded  ") == "  padded  "
    for bad in ("short", "a" * 129):
        with pytest.raises(ValueError, match="password"):
            validation.check_password(bad)


def test_name_rules() -> None:
    assert validation.normalize_name("  Asha  ") == "Asha"
    for bad in ("", "   ", "x" * 51, "bad\nname", "tab\tname"):
        with pytest.raises(ValueError, match="name"):
            validation.normalize_name(bad)


# ----------------------------------------------------------------- passwords


def make_passwords(workers: int = 2, max_waiting: int = 4) -> PasswordService:
    return PasswordService(
        memory_cost_kib=8192, time_cost=1, parallelism=1, workers=workers, max_waiting=max_waiting
    )


async def test_hash_is_argon2id_salted_and_verifies() -> None:
    service = make_passwords()
    try:
        first, second = await service.hash("pw-one-two"), await service.hash("pw-one-two")
        assert first.startswith("$argon2id$")
        assert first != second
        assert (await service.verify(first, "pw-one-two")).valid
        assert not (await service.verify(first, "pw-one-twO")).valid
    finally:
        service.close()


async def test_long_passwords_are_not_truncated() -> None:
    service = make_passwords()
    try:
        stored = await service.hash("a" * 127 + "b")
        assert not (await service.verify(stored, "a" * 127 + "c")).valid
    finally:
        service.close()


@pytest.mark.parametrize(
    "stored", ["", "garbage", "$argon2id$broken", "$2b$12$abcdefghijklmnopqrstuv"]
)
async def test_damaged_hashes_are_invalid_not_errors(stored: str) -> None:
    service = make_passwords()
    try:
        assert not (await service.verify(stored, "whatever")).valid
    finally:
        service.close()


async def test_unknown_account_is_invalid_and_costs_a_real_verification() -> None:
    service = make_passwords()
    try:
        stored = await service.hash("pw-one-two")
        started = time.perf_counter()
        await service.verify(stored, "wrong-password")
        known = time.perf_counter() - started
        started = time.perf_counter()
        result = await service.verify(None, "wrong-password")
        unknown = time.perf_counter() - started
        assert not result.valid
        assert unknown > known * 0.3  # same order of magnitude, not an instant return
    finally:
        service.close()


async def test_old_cost_parameters_request_a_rehash() -> None:
    weak = PasswordService(memory_cost_kib=8, time_cost=1, parallelism=1, workers=1, max_waiting=1)
    strong = make_passwords()
    try:
        stored = await weak.hash("pw-one-two")
        result = await strong.verify(stored, "pw-one-two")
        assert result.valid
        assert result.needs_rehash
        assert not (await strong.verify(await strong.hash("pw-one-two"), "pw-one-two")).needs_rehash
    finally:
        weak.close()
        strong.close()


async def test_event_loop_stays_responsive_while_hashing() -> None:
    service = PasswordService(
        memory_cost_kib=65536, time_cost=3, parallelism=1, workers=2, max_waiting=4
    )
    try:
        gaps: list[float] = []

        async def ticker() -> None:
            last = time.perf_counter()
            for _ in range(40):
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        await asyncio.gather(ticker(), service.hash("pw-one-two"), service.hash("pw-one-two"))
        assert max(gaps) < 0.25, f"event loop stalled for {max(gaps):.3f}s"
    finally:
        service.close()


async def test_excess_load_gets_a_fast_503() -> None:
    service = PasswordService(
        memory_cost_kib=65536, time_cost=3, parallelism=1, workers=1, max_waiting=1
    )
    try:
        results = await asyncio.gather(
            *(service.hash("pw-one-two") for _ in range(5)), return_exceptions=True
        )
        busy = [r for r in results if isinstance(r, AppError)]
        assert busy
        assert all(r.status_code == 503 and r.code == "SERVICE_BUSY" for r in busy)
        assert busy[0].headers == {"Retry-After": "2"}
        assert any(isinstance(r, str) for r in results)  # the admitted ones still succeeded
    finally:
        service.close()


# -------------------------------------------------------------------- tokens


def tokens(ttl: timedelta = timedelta(hours=1)) -> TokenService:
    return TokenService(secret=TEST_JWT_SECRET, issuer="krikbuzz", audience="krikbuzz-web", ttl=ttl)


def test_issue_and_verify_round_trip() -> None:
    user_id = uuid.uuid4()
    issued = tokens().issue(user_id)
    assert tokens().verify(issued.token) == user_id
    assert issued.expires_at > datetime.now(UTC)


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-jwt",
        "a.b.c",
        make_token(secret="x" * 40),  # wrong signature
        make_token(algorithm="HS512"),  # algorithm not allowed
        make_token(iss="someone-else"),
        make_token(aud="other-app"),
        make_token(sub="not-a-uuid"),
        make_token(drop=("exp",)),
        make_token(drop=("iat",)),
        make_token(drop=("sub",)),
        make_token(drop=("iss",)),
        make_token(drop=("aud",)),
    ],
)
def test_bad_tokens_are_rejected(token: str) -> None:
    with pytest.raises(TokenError) as caught:
        tokens().verify(token)
    assert not caught.value.expired


def test_expired_token_is_flagged_as_expired() -> None:
    with pytest.raises(TokenError) as caught:
        tokens().verify(make_token(expires_in=timedelta(seconds=-30)))
    assert caught.value.expired


def test_alg_none_is_rejected() -> None:
    import base64
    import json

    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    now = int(time.time())
    forged = (
        part({"alg": "none", "typ": "JWT"})
        + "."
        + part(
            {
                "sub": str(uuid.uuid4()),
                "iss": "krikbuzz",
                "aud": "krikbuzz-web",
                "iat": now,
                "exp": now + 600,
            }
        )
        + "."
    )
    with pytest.raises(TokenError):
        tokens().verify(forged)


# ----------------------------------------------------------------- client IP


def fake_request(peer: str | None, forwarded: str | None = None) -> Request:
    headers = {"x-forwarded-for": forwarded} if forwarded is not None else {}
    return cast(
        Request,
        SimpleNamespace(client=SimpleNamespace(host=peer) if peer else None, headers=headers),
    )


def test_forwarded_header_is_ignored_without_trusted_proxies() -> None:
    assert client_ip(fake_request("203.0.113.9", "1.2.3.4"), ()) == "203.0.113.9"


def test_forwarded_header_is_ignored_from_untrusted_peers() -> None:
    trusted = parse_networks(["10.0.0.0/8"])
    assert client_ip(fake_request("203.0.113.9", "1.2.3.4"), trusted) == "203.0.113.9"


def test_forwarded_header_is_used_from_a_trusted_proxy_right_to_left() -> None:
    trusted = parse_networks(["10.0.0.0/8"])
    # the left-most entry is attacker-supplied; the proxy appended 198.51.100.7
    assert client_ip(fake_request("10.0.0.2", "6.6.6.6, 198.51.100.7"), trusted) == "198.51.100.7"
    assert client_ip(fake_request("10.0.0.2", "198.51.100.7, 10.0.0.3"), trusted) == "198.51.100.7"


def test_malformed_forwarded_header_falls_back_to_the_peer() -> None:
    trusted = parse_networks(["10.0.0.0/8"])
    assert client_ip(fake_request("10.0.0.2", "garbage"), trusted) == "10.0.0.2"
    assert client_ip(fake_request("10.0.0.2"), trusted) == "10.0.0.2"
    assert client_ip(fake_request(None), ()) == "unknown"
