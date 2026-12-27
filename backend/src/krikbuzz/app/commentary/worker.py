"""Bounded, leader-owned micro-batching AI commentary worker.

Design properties:
- Never runs inside the delivery transaction and never blocks ball commits or fan-out.
- Claims jobs from `ball_commentary` using `FOR UPDATE SKIP LOCKED` + unique `claim_token`.
- Releases all DB locks/connections before calling `LLMRouter`.
- Uses bounded micro-batching (`batch_size`, `max_wait_s`) without immediately dispatching
  singletons when `batch_size > 1` and the partial wait window has not elapsed.
- Validates every returned item independently against its own ball facts (partial batch recovery).
- Temporary failures mark jobs `delayed` with capped exponential backoff (never burning
  permanent failure allowance). Invalid credentials pause cleanly without hammering the API.
- Publishes `commentary` frames (referencing `ballSeq`, never top-level `seq`) strictly after
  database commit via the outbox.
"""

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.ai.budget import AIBudgetGuard
from krikbuzz.app.live.payload import control_frame
from krikbuzz.domain.commentary import (
    build_commentary_input,
    build_deterministic_commentary,
    is_priority_delivery,
    validate_batch_response,
)
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.db import live as live_db
from krikbuzz.infra.db.commentary import ClaimedJob
from krikbuzz.infra.llm import (
    LLMBudgetExceeded,
    LLMCircuitOpen,
    LLMConfigError,
    LLMMalformedResponse,
    LLMRateLimited,
    LLMRouter,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
)

log = logging.getLogger(__name__)

COMMENTARY_BATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "seq": {"type": "integer"},
                    "commentary": {"type": "string"},
                },
                "required": ["seq", "commentary"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

COMMENTARY_SYSTEM_PROMPT = """You are a crisp, lively live cricket commentator.
For EACH delivery object in the input JSON array, write EXACTLY ONE concise sentence
(about 6-18 words) in plain text and return it paired with the exact same `seq`.

Rules:
- Use ONLY facts explicitly present in THAT delivery's JSON object. Never mix facts across balls.
- Never invent shot type/direction, field positions, delivery type (yorker, bouncer, slower ball),
  bowling speed, pitch/swing/turn, crowd reaction, weather, stadium, emotions, previous-ball
  comparisons, streaks, or milestones (fifty, hundred, record, maiden).
- Mention "four"/"six"/"boundary" ONLY when `boundary` is 4 or 6.
- Mention dismissal/wicket ONLY when `wicket` is non-null, using the exact `wicket.kind`.
- On a run-out, never credit the bowler with the wicket.
- On a wide, never credit runs to the batter.
- Mention "wide", "no-ball", "bye", "leg-bye", or "free hit" ONLY when recorded for that ball.
- No emojis, no markdown, no hashtags, no URLs, no extra commentary outside the JSON schema."""

PublishCallback = Callable[[list[tuple[int, str]]], Awaitable[None]]


def commentary_frame(
    *,
    cycle_no: int,
    ball_seq: int,
    status: str,
    commentary: str | None = None,
) -> str:
    """WebSocket `commentary` control frame. Uses `ballSeq` (NEVER top-level `seq`)."""
    fields: dict[str, Any] = {
        "matchId": live_db.PUBLIC_ID,
        "cycle": cycle_no,
        "ballSeq": ball_seq,
        "status": status,
    }
    if status == "ready" and commentary is not None:
        fields["commentary"] = commentary
    return control_frame("commentary", **fields)


class CommentaryWorker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        router: LLMRouter,
        *,
        batch_size: int = 4,
        max_wait_s: float = 9.0,
        max_tokens_per_item: int = 60,
        min_spacing_s: float = 0.0,
        max_permanent_failures: int = 5,
        daily_budget: int = 0,
        recovery_rpm: int = 10,
        timeout_s: float = 6.0,
        mode: Literal["all", "priority"] = "all",
        budget_guard: AIBudgetGuard | None = None,
        publisher: PublishCallback | None = None,
    ) -> None:
        self._sessions = sessions
        self._router = router
        self._batch_size = max(1, min(batch_size, 12))
        self._max_wait_s = max(0.2, max_wait_s)
        self._max_tokens_per_item = max(32, max_tokens_per_item)
        self._min_spacing_s = max(0.0, min_spacing_s)
        self._max_permanent = max(1, min(max_permanent_failures, 5))
        self._daily_budget = max(0, daily_budget)
        self._recovery_interval_s = 60.0 / max(1, recovery_rpm)
        self._timeout_s = max(1.0, timeout_s)
        self._mode = mode
        self._budget_guard = budget_guard
        self._publisher = publisher
        self._wake = asyncio.Event()
        self._last_request_at = 0.0
        self._last_recovery_at = 0.0
        self._recovery_counter = 0
        self._first_pending_seen_at: float | None = None
        self._paused_until = 0.0
        self._daily_day = datetime.now(UTC).date()
        self._daily_requests = 0

        # Lightweight in-memory process metrics (zero secrets/prompts).
        self.generated_count = 0
        self.fallback_count = 0
        self.validation_rejections = 0
        self.provider_failures = 0
        self.recovery_generated = 0
        self._batch_sizes: deque[int] = deque(maxlen=200)
        self._latencies_ms: deque[float] = deque(maxlen=200)

    def wake(self) -> None:
        self._wake.set()

    def set_publisher(self, publisher: PublishCallback | None) -> None:
        self._publisher = publisher

    def metrics(self) -> dict[str, Any]:
        avg_batch = (
            round(sum(self._batch_sizes) / len(self._batch_sizes), 2) if self._batch_sizes else None
        )
        avg_lat = (
            round(sum(self._latencies_ms) / len(self._latencies_ms), 1)
            if self._latencies_ms
            else None
        )
        return {
            "enabled": self._router.is_configured("commentary"),
            "mode": self._mode,
            "batchSize": self._batch_size,
            "maxWaitS": self._max_wait_s,
            "dailyBudget": self._daily_budget,
            "dailyRequestsUsed": self._daily_requests,
            "generated": self.generated_count,
            "fallbackGenerated": self.fallback_count,
            "recoveryGenerated": self.recovery_generated,
            "validationRejections": self.validation_rejections,
            "providerFailures": self.provider_failures,
            "avgBatchSize": avg_batch,
            "avgLatencyMs": avg_lat,
            "paused": time.monotonic() < self._paused_until,
        }

    def _check_daily_budget(self) -> bool:
        today = datetime.now(UTC).date()
        if today != self._daily_day:
            self._daily_day = today
            self._daily_requests = 0
        return not (self._daily_budget > 0 and self._daily_requests >= self._daily_budget)

    async def run(self) -> None:
        """Main leader-owned loop. Exits cleanly on cancellation."""
        while True:
            if not self._router.is_configured("commentary"):
                self._wake.clear()
                await asyncio.sleep(5.0)
                continue

            now = time.monotonic()
            if now < self._paused_until:
                await asyncio.sleep(min(5.0, self._paused_until - now))
                continue

            if not self._check_daily_budget():
                await asyncio.sleep(10.0)
                continue

            try:
                processed = await self.step_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("commentary_loop_error", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(1.0)
                continue

            if not processed:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=0.5)

    async def step_once(self, *, force_flush: bool = False) -> int:
        """Run at most one claim-generate-persist cycle. Returns number of jobs processed."""
        if not self._router.is_configured("commentary") or not self._check_daily_budget():
            return 0

        now = time.monotonic()
        spacing_ok = self._min_spacing_s <= 0 or now - self._last_request_at >= self._min_spacing_s
        if self._mode != "priority" and not spacing_ok:
            return 0

        routine_jobs: list[ClaimedJob] = []
        jobs: list[ClaimedJob] = []
        is_historical = False

        async with self._sessions() as session, session.begin():
            if self._mode == "priority":
                due_live = await commentary_db.list_due_live_payloads(
                    session, limit=max(32, self._batch_size * 4)
                )
                if due_live:
                    routine_seqs = [
                        seq for seq, payload in due_live if not is_priority_delivery(payload)
                    ]
                    ai_seqs = [seq for seq, payload in due_live if is_priority_delivery(payload)]
                    if ai_seqs:
                        if self._first_pending_seen_at is None:
                            self._first_pending_seen_at = now
                    else:
                        self._first_pending_seen_at = None

                    # Routine deterministic deliveries publish immediately without waiting for
                    # AI batching or LLM spacing delays.
                    if routine_seqs:
                        routine_jobs = await commentary_db.claim_jobs_by_seqs(
                            session, seqs=routine_seqs, live_lane=True
                        )
                    if ai_seqs and spacing_ok:
                        waited = now - (self._first_pending_seen_at or now)
                        should_claim_ai = (
                            force_flush
                            or self._batch_size == 1
                            or len(ai_seqs) >= self._batch_size
                            or waited >= self._max_wait_s
                        )
                        if should_claim_ai:
                            jobs = await commentary_db.claim_jobs_by_seqs(
                                session, seqs=ai_seqs[: self._batch_size], live_lane=True
                            )
                            if jobs:
                                self._first_pending_seen_at = None
                    if not routine_jobs and not jobs:
                        return 0
                else:
                    self._first_pending_seen_at = None
                    if not spacing_ok:
                        return 0
                    if not force_flush and now - self._last_recovery_at < self._recovery_interval_s:
                        return 0
                    prefer_oldest = (self._recovery_counter % 5) == 4
                    jobs = await commentary_db.claim_jobs(
                        session,
                        limit=self._batch_size,
                        prefer_oldest=prefer_oldest,
                        live_lane=False,
                    )
                    is_historical = True
                    if jobs:
                        self._recovery_counter += 1
                        self._last_recovery_at = now
            else:
                live_due = await commentary_db.count_due_jobs(session, live_only=True)
                if live_due > 0:
                    if self._first_pending_seen_at is None:
                        self._first_pending_seen_at = now
                    waited = now - self._first_pending_seen_at
                    should_claim = (
                        force_flush
                        or self._batch_size == 1
                        or live_due >= self._batch_size
                        or waited >= self._max_wait_s
                    )
                    if not should_claim:
                        return 0
                    jobs = await commentary_db.claim_jobs(
                        session, limit=self._batch_size, live_lane=True
                    )
                    is_historical = False
                    if jobs:
                        self._first_pending_seen_at = None
                else:
                    self._first_pending_seen_at = None
                    if not force_flush and now - self._last_recovery_at < self._recovery_interval_s:
                        return 0
                    # Starvation guard: every 5th recovery claim picks the oldest job first.
                    prefer_oldest = (self._recovery_counter % 5) == 4
                    jobs = await commentary_db.claim_jobs(
                        session,
                        limit=self._batch_size,
                        prefer_oldest=prefer_oldest,
                        live_lane=False,
                    )
                    is_historical = True
                    if jobs:
                        self._recovery_counter += 1
                        self._last_recovery_at = now

        processed = 0
        if routine_jobs:
            routine_facts = {j.seq: build_commentary_input(j.payload) for j in routine_jobs}
            await self._write_deterministic_all(
                routine_jobs, routine_facts, model_label="priority_template"
            )
            processed += len(routine_jobs)

        if jobs:
            await self._process_batch(jobs, is_historical=is_historical)
            processed += len(jobs)

        return processed

    async def _process_batch(self, jobs: list[ClaimedJob], *, is_historical: bool) -> None:
        facts_by_seq = {j.seq: build_commentary_input(j.payload) for j in jobs}

        # In `priority` mode, routine balls get instant contextual deterministic commentary
        # (honestly tagged provider='deterministic') while high-impact balls go to the LLM.
        if self._mode == "priority":
            routine_jobs = [j for j in jobs if not is_priority_delivery(j.payload)]
            ai_jobs = [j for j in jobs if is_priority_delivery(j.payload)]
            if routine_jobs:
                await self._write_deterministic_all(
                    routine_jobs, facts_by_seq, model_label="priority_template"
                )
            jobs = ai_jobs
            if not jobs:
                return

        self._last_request_at = time.monotonic()
        self._daily_requests += 1
        self._batch_sizes.append(len(jobs))

        expected_seqs = [j.seq for j in jobs]
        user_payload = json.dumps(
            [facts_by_seq[s] for s in expected_seqs], separators=(",", ":"), ensure_ascii=False
        )
        max_tokens = min(1024, self._max_tokens_per_item * len(jobs) + 48)
        started = time.perf_counter()

        try:
            resp = await self._router.generate_json(
                "commentary",
                system_prompt=COMMENTARY_SYSTEM_PROMPT,
                user_payload=user_payload,
                schema=COMMENTARY_BATCH_SCHEMA,
                schema_name="ball_commentary_batch",
                max_tokens=max_tokens,
                temperature=0.3,
                timeout_s=self._timeout_s,
                max_retries=1,
            )
        except LLMConfigError as exc:
            self.provider_failures += 1
            self._paused_until = time.monotonic() + 60.0
            log.warning("commentary_config_error_paused", extra={"error_type": type(exc).__name__})
            await self._delay_all(jobs, type(exc).__name__, backoff_s=60.0)
            return
        except LLMBudgetExceeded as exc:
            self.provider_failures += 1
            log.warning("commentary_budget_fallback", extra={"error_type": type(exc).__name__})
            await self._write_deterministic_all(jobs, facts_by_seq, model_label="budget_fallback")
            return
        except LLMCircuitOpen as exc:
            self.provider_failures += 1
            log.warning("commentary_circuit_open", extra={"error_type": type(exc).__name__})
            await self._delay_all(jobs, type(exc).__name__, backoff_s=15.0)
            return
        except (LLMTimeout, LLMUnavailable, LLMRateLimited, LLMSaturated) as exc:
            self.provider_failures += 1
            if isinstance(exc, LLMRateLimited) and exc.retry_after_s is not None:
                backoff = min(300.0, max(1.0, exc.retry_after_s))
            else:
                backoff = self._backoff_for(max(j.attempts for j in jobs))
            await self._delay_all(jobs, type(exc).__name__, backoff_s=backoff)
            return
        except LLMMalformedResponse as exc:
            self.provider_failures += 1
            err_code = "malformed:content_filter" if exc.content_filtered else type(exc).__name__
            await self._malformed_fallback_all(
                jobs,
                facts_by_seq,
                err_code,
                immediate=exc.content_filtered,
            )
            return

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self._latencies_ms.append(float(elapsed_ms))
        valid, invalid = validate_batch_response(resp.data, expected_seqs, facts_by_seq)
        job_by_seq = {j.seq: j for j in jobs}
        outbox_to_publish: list[tuple[int, str]] = []

        validation_fallbacks_written = 0
        validation_max = min(self._max_permanent, 2)

        async with self._sessions() as session, session.begin():
            for seq, text_val in valid.items():
                job = job_by_seq[seq]
                frame = commentary_frame(
                    cycle_no=job.cycle_no,
                    ball_seq=seq,
                    status="ready",
                    commentary=text_val,
                )
                oid = await commentary_db.mark_ready(
                    session,
                    seq=seq,
                    claim_token=job.claim_token,
                    commentary_text=text_val,
                    provider=resp.provider,
                    model=resp.model,
                    latency_ms=elapsed_ms,
                    outbox_frame=frame,
                )
                if oid is not None:
                    outbox_to_publish.append((oid, frame))
                    self.generated_count += 1
                    if is_historical:
                        self.recovery_generated += 1

            for seq, reason in invalid.items():
                job = job_by_seq[seq]
                self.validation_rejections += 1
                err_code = f"validation:{reason}"
                log.info(
                    "commentary_validation_rejected",
                    extra={"ball_seq": seq, "reason": reason, "attempt": job.attempts},
                )
                if job.permanent_failures + 1 >= validation_max:
                    line = build_deterministic_commentary(facts_by_seq[seq])
                    fb_frame = commentary_frame(
                        cycle_no=job.cycle_no,
                        ball_seq=seq,
                        status="ready",
                        commentary=line,
                    )
                    oid = await commentary_db.mark_validation_fallback(
                        session,
                        seq=seq,
                        claim_token=job.claim_token,
                        commentary_text=line,
                        latency_ms=elapsed_ms,
                        error_code=err_code,
                        max_permanent=self._max_permanent,
                        outbox_frame=fb_frame,
                    )
                    if oid is not None:
                        outbox_to_publish.append((oid, fb_frame))
                        self.fallback_count += 1
                        validation_fallbacks_written += 1
                else:
                    unavail_frame = commentary_frame(
                        cycle_no=job.cycle_no,
                        ball_seq=seq,
                        status="unavailable",
                    )
                    outcome = await commentary_db.mark_permanent_failure(
                        session,
                        seq=seq,
                        claim_token=job.claim_token,
                        error_code=err_code,
                        max_permanent=self._max_permanent,
                        retry_backoff_s=5.0,
                        unavailable_frame=unavail_frame,
                    )
                    if (
                        outcome is not None
                        and outcome[0] == "unavailable"
                        and outcome[1] is not None
                    ):
                        outbox_to_publish.append((outcome[1], unavail_frame))

        if outbox_to_publish and self._publisher is not None:
            await self._publisher(outbox_to_publish)
        if self._budget_guard is not None and validation_fallbacks_written > 0:
            for _ in range(validation_fallbacks_written):
                await self._budget_guard.record_fallback(
                    feature="commentary",
                    provider="deterministic",
                    deployment="validation_fallback",
                )

    async def _write_deterministic_all(
        self,
        jobs: list[ClaimedJob],
        facts_by_seq: dict[int, dict[str, Any]],
        *,
        model_label: str,
    ) -> None:
        """Persist strictly grounded deterministic commentary honestly tagged as non-LLM."""
        outbox_to_publish: list[tuple[int, str]] = []
        written_count = 0
        async with self._sessions() as session, session.begin():
            for job in jobs:
                line = build_deterministic_commentary(facts_by_seq[job.seq])
                frame = commentary_frame(
                    cycle_no=job.cycle_no,
                    ball_seq=job.seq,
                    status="ready",
                    commentary=line,
                )
                oid = await commentary_db.mark_ready(
                    session,
                    seq=job.seq,
                    claim_token=job.claim_token,
                    commentary_text=line,
                    provider="deterministic",
                    model=model_label,
                    latency_ms=0,
                    outbox_frame=frame,
                )
                if oid is not None:
                    outbox_to_publish.append((oid, frame))
                    self.fallback_count += 1
                    written_count += 1
        if outbox_to_publish and self._publisher is not None:
            await self._publisher(outbox_to_publish)
        if self._budget_guard is not None and written_count > 0:
            for _ in range(written_count):
                await self._budget_guard.record_fallback(
                    feature="commentary", provider="deterministic", deployment=model_label
                )

    async def _delay_all(
        self, jobs: list[ClaimedJob], error_code: str, *, backoff_s: float
    ) -> None:
        outbox_to_publish: list[tuple[int, str]] = []
        async with self._sessions() as session, session.begin():
            for job in jobs:
                # Emit one `delayed` frame only on the first transition out of `pending`.
                frame = (
                    commentary_frame(cycle_no=job.cycle_no, ball_seq=job.seq, status="delayed")
                    if job.prev_status == "pending"
                    else None
                )
                oid = await commentary_db.mark_delayed(
                    session,
                    seq=job.seq,
                    claim_token=job.claim_token,
                    error_code=error_code,
                    backoff_s=backoff_s,
                    outbox_frame=frame,
                )
                if oid is not None and frame is not None:
                    outbox_to_publish.append((oid, frame))
        if outbox_to_publish and self._publisher is not None:
            await self._publisher(outbox_to_publish)

    async def _malformed_fallback_all(
        self,
        jobs: list[ClaimedJob],
        facts_by_seq: dict[int, dict[str, Any]],
        error_code: str,
        *,
        immediate: bool = False,
    ) -> None:
        """Bound retries for malformed LLM responses and fall back to grounded text."""
        outbox_to_publish: list[tuple[int, str]] = []
        fallbacks_written = 0
        retry_cap = min(self._max_permanent, 2)
        async with self._sessions() as session, session.begin():
            for job in jobs:
                if immediate or job.permanent_failures + 1 >= retry_cap:
                    line = build_deterministic_commentary(facts_by_seq[job.seq])
                    fb_frame = commentary_frame(
                        cycle_no=job.cycle_no,
                        ball_seq=job.seq,
                        status="ready",
                        commentary=line,
                    )
                    oid = await commentary_db.mark_validation_fallback(
                        session,
                        seq=job.seq,
                        claim_token=job.claim_token,
                        commentary_text=line,
                        latency_ms=0,
                        error_code=error_code,
                        max_permanent=self._max_permanent,
                        outbox_frame=fb_frame,
                    )
                    if oid is not None:
                        outbox_to_publish.append((oid, fb_frame))
                        self.fallback_count += 1
                        fallbacks_written += 1
                else:
                    unavail_frame = commentary_frame(
                        cycle_no=job.cycle_no, ball_seq=job.seq, status="unavailable"
                    )
                    outcome = await commentary_db.mark_permanent_failure(
                        session,
                        seq=job.seq,
                        claim_token=job.claim_token,
                        error_code=error_code,
                        max_permanent=self._max_permanent,
                        retry_backoff_s=5.0,
                        unavailable_frame=unavail_frame,
                    )
                    if (
                        outcome is not None
                        and outcome[0] == "unavailable"
                        and outcome[1] is not None
                    ):
                        outbox_to_publish.append((outcome[1], unavail_frame))
        if outbox_to_publish and self._publisher is not None:
            await self._publisher(outbox_to_publish)
        if self._budget_guard is not None and fallbacks_written > 0:
            for _ in range(fallbacks_written):
                await self._budget_guard.record_fallback(
                    feature="commentary",
                    provider="deterministic",
                    deployment="validation_fallback",
                )

    async def _fail_permanent_all(self, jobs: list[ClaimedJob], error_code: str) -> None:
        outbox_to_publish: list[tuple[int, str]] = []
        async with self._sessions() as session, session.begin():
            for job in jobs:
                unavail_frame = commentary_frame(
                    cycle_no=job.cycle_no, ball_seq=job.seq, status="unavailable"
                )
                outcome = await commentary_db.mark_permanent_failure(
                    session,
                    seq=job.seq,
                    claim_token=job.claim_token,
                    error_code=error_code,
                    max_permanent=self._max_permanent,
                    retry_backoff_s=5.0,
                    unavailable_frame=unavail_frame,
                )
                if outcome is not None and outcome[0] == "unavailable" and outcome[1] is not None:
                    outbox_to_publish.append((outcome[1], unavail_frame))
        if outbox_to_publish and self._publisher is not None:
            await self._publisher(outbox_to_publish)

    @staticmethod
    def _backoff_for(attempts: int) -> float:
        base = min(300.0, 1.0 * (2 ** max(0, min(attempts - 1, 9))))
        jitter = 0.5 + (secrets.randbelow(1000) / 1000.0)
        return max(1.0, min(300.0, base * jitter))
