"""Web Push sender abstraction with lazy `pywebpush` import (zero overhead when disabled)."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from krikbuzz.infra.push.security import (
    InvalidPushEndpoint,
    redact_endpoint,
    validate_push_endpoint,
)

log = logging.getLogger(__name__)

SendOutcome = Literal["sent", "expired", "transient_error", "permanent_error", "config_error"]


@dataclass(frozen=True, slots=True)
class PushTarget:
    subscription_id: str
    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True, slots=True)
class PushSendResult:
    outcome: SendOutcome
    status_code: int | None = None
    error_code: str | None = None


class PushSender(Protocol):
    async def send(self, target: PushTarget, payload: dict[str, Any]) -> PushSendResult: ...


class DisabledPushSender:
    async def send(self, target: PushTarget, payload: dict[str, Any]) -> PushSendResult:
        del target, payload
        return PushSendResult(outcome="config_error", error_code="push_disabled")


class WebPushSender:
    """Standards-based VAPID + RFC 8291 Web Push sender using `pywebpush` off the event loop."""

    def __init__(
        self,
        *,
        vapid_private_key: str,
        vapid_subject: str,
        timeout_s: float = 5.0,
        ttl_s: int = 300,
    ) -> None:
        self._private_key = vapid_private_key
        self._subject = vapid_subject
        self._timeout_s = max(1.0, min(timeout_s, 15.0))
        self._ttl_s = max(30, min(ttl_s, 86_400))

    async def send(self, target: PushTarget, payload: dict[str, Any]) -> PushSendResult:
        try:
            # Re-validate endpoint + DNS at send time to defeat DNS rebinding / SSRF.
            safe_url = validate_push_endpoint(target.endpoint, resolve_dns=True)
        except InvalidPushEndpoint as exc:
            log.warning(
                "push_endpoint_blocked",
                extra={"endpoint": redact_endpoint(target.endpoint), "reason": str(exc)},
            )
            return PushSendResult(outcome="permanent_error", error_code="invalid_endpoint")

        return await asyncio.to_thread(self._send_sync, safe_url, target, payload)

    def _send_sync(
        self, safe_url: str, target: PushTarget, payload: dict[str, Any]
    ) -> PushSendResult:
        import requests
        from pywebpush import WebPushException, webpush  # lazy import

        sub_info = {
            "endpoint": safe_url,
            "keys": {"p256dh": target.p256dh, "auth": target.auth},
        }
        # Disable redirects via a dedicated requests Session so SSRF cannot bounce off allowlist.
        sess = requests.Session()
        sess.max_redirects = 0
        try:
            resp = webpush(
                subscription_info=sub_info,
                data=json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
                vapid_private_key=self._private_key,
                vapid_claims={"sub": self._subject},
                ttl=self._ttl_s,
                timeout=self._timeout_s,
                requests_session=sess,
            )
            code = int(getattr(resp, "status_code", 201))
            if 200 <= code < 300:
                return PushSendResult(outcome="sent", status_code=code)
            if code in (404, 410):
                return PushSendResult(
                    outcome="expired", status_code=code, error_code=f"http_{code}"
                )
            if code == 429 or code >= 500:
                return PushSendResult(
                    outcome="transient_error", status_code=code, error_code=f"http_{code}"
                )
            return PushSendResult(
                outcome="permanent_error", status_code=code, error_code=f"http_{code}"
            )
        except WebPushException as exc:
            err_code: int | None = (
                int(exc.response.status_code) if exc.response is not None else None
            )
            if err_code in (404, 410):
                return PushSendResult(
                    outcome="expired", status_code=err_code, error_code=f"http_{err_code}"
                )
            if err_code in (401, 403):
                return PushSendResult(
                    outcome="config_error", status_code=err_code, error_code=f"http_{err_code}"
                )
            if err_code is None or err_code == 429 or err_code >= 500:
                return PushSendResult(
                    outcome="transient_error",
                    status_code=err_code,
                    error_code=f"http_{err_code}" if err_code else "push_error",
                )
            return PushSendResult(
                outcome="permanent_error", status_code=err_code, error_code=f"http_{err_code}"
            )
        except requests.Timeout, TimeoutError:
            return PushSendResult(outcome="transient_error", error_code="timeout")
        except requests.TooManyRedirects:
            return PushSendResult(outcome="permanent_error", error_code="redirect_blocked")
        except Exception as exc:
            log.warning(
                "push_send_failed",
                extra={"endpoint": redact_endpoint(safe_url), "error_type": type(exc).__name__},
            )
            return PushSendResult(outcome="transient_error", error_code=type(exc).__name__)
        finally:
            sess.close()
