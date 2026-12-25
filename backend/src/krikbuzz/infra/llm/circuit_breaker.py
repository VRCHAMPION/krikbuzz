"""Lightweight asyncio-safe circuit breaker for outbound AI provider calls."""

import time
from typing import Any, Literal

CircuitState = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    """Bounded outage guard: closed -> open -> half_open -> closed.

    Only transient failures (timeouts, 408/429/5xx, network errors) advance the failure count;
    caller mistakes, configuration errors, and content-filter rejections are handled separately.
    """

    def __init__(self, *, failure_threshold: int = 5, cooldown_s: float = 30.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._cooldown_s = max(1.0, cooldown_s)
        self._state: CircuitState = "closed"
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._half_open_in_flight = False
        self._last_failure_category: str | None = None
        self._last_success_epoch: float | None = None

    @property
    def state(self) -> CircuitState:
        if self._state == "open" and time.monotonic() >= self._open_until:
            return "half_open"
        return self._state

    def allow_request(self) -> bool:
        now = time.monotonic()
        if self._state == "closed":
            return True
        if self._state == "open":
            if now >= self._open_until:
                self._state = "half_open"
                self._half_open_in_flight = True
                return True
            return False
        # half_open: allow a single probe request at a time
        if not self._half_open_in_flight:
            self._half_open_in_flight = True
            return True
        return False

    def record_success(self) -> None:
        self._state = "closed"
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._half_open_in_flight = False
        self._last_success_epoch = time.time()

    def record_failure(self, category: str) -> None:
        self._last_failure_category = category
        if self._state == "half_open":
            self._state = "open"
            self._half_open_in_flight = False
            self._open_until = time.monotonic() + self._cooldown_s
            return
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._failure_threshold:
            self._state = "open"
            self._open_until = time.monotonic() + self._cooldown_s
            self._half_open_in_flight = False

    def snapshot(self) -> dict[str, Any]:
        st = self.state
        remaining = max(0.0, self._open_until - time.monotonic()) if st == "open" else 0.0
        return {
            "state": st,
            "consecutiveFailures": self._consecutive_failures,
            "cooldownRemainingS": round(remaining, 1),
            "lastFailureCategory": self._last_failure_category,
            "lastSuccessAt": self._last_success_epoch,
        }
