"""Leader-owned asynchronous G2 innings & completed-match summary worker."""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.payload import control_frame
from krikbuzz.app.live.service import DeliveryContext
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.domain.intelligence import (
    SummaryFact,
    SummaryFactsBundle,
    build_summary_facts,
    render_deterministic_summary,
    validate_summary_output,
)
from krikbuzz.infra.db import intelligence as intel_db
from krikbuzz.infra.db import live as live_db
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

SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "summary": {"type": "string"},
        "highlights": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "factKey": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["factKey", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "summary", "highlights"],
    "additionalProperties": False,
}

SUMMARY_SYSTEM_PROMPT = """You write concise, factual cricket match and innings summaries.
Given a JSON bundle of authoritative facts:
1. Write a short factual `headline` (<= 100 chars).
2. Write a 1-2 sentence `summary` (<= 300 chars).
3. Select EXACTLY THREE distinct facts and write one crisp single-sentence highlight per `factKey`.

Rules:
- Use ONLY numbers, scores, player names, team names, and events present in the input facts.
- Check `inningsRole` strictly:
  - When `inningsRole` is `setting_target` (`innings: 1`, `isChasing: false`), `battingTeam`
    SETS `targetSetForOpposition` for `bowlingTeam`. NEVER claim they were chasing, fell short,
    needed runs, won, lost, or tied.
  - When `inningsRole` is `chasing_target` (`innings: 2`, `isChasing: true`), `battingTeam` is
    chasing `chaseTarget`; only state a win, loss, shortfall, or tie if `completed: true` and it
    matches `resultText` / `winner` / `margin`.
- Never invent weather, pitch, crowd, shot directions, speeds, emotions, win probabilities, or
  tactical claims.
- Mention milestones (fifty, century, hat-trick, five-for) ONLY if explicitly stated in the facts.
- Keep team winner and margin identical to `winner` / `margin` / `resultText`.
- Return ONLY JSON matching the schema."""

PublishCallback = Callable[[list[tuple[int, str]]], Awaitable[None]]


def summary_frame(
    *,
    cycle_no: int,
    summary_type: str,
    innings: int,
    status: str,
    headline: str,
    highlights: list[dict[str, str]],
) -> str:
    """WebSocket `innings_summary` frame (never sets top-level `seq`)."""
    return control_frame(
        "innings_summary",
        matchId=live_db.PUBLIC_ID,
        cycle=cycle_no,
        summaryType=summary_type,
        innings=innings,
        status=status,
        headline=headline,
        highlights=highlights,
    )


def _bundle_from_dict(data: dict[str, Any]) -> SummaryFactsBundle:
    facts = tuple(
        SummaryFact(
            fact_key=str(f["factKey"]),
            category=str(f["category"]),
            text=str(f["text"]),
            numeric_values=tuple(str(x) for x in f.get("numericValues", [])),
            entity_names=tuple(str(x) for x in f.get("entityNames", [])),
            evidence_seqs=tuple(int(x) for x in f.get("evidenceSeqs", [])),
        )
        for f in data.get("facts", [])
    )
    return SummaryFactsBundle(
        cycle=int(data["cycle"]),
        summary_type=data["summaryType"],
        innings=int(data["innings"]),
        source_seq=int(data["sourceSeq"]),
        completed=bool(data["completed"]),
        team_names=tuple(str(x) for x in data.get("teamNames", [])),
        player_names=tuple(str(x) for x in data.get("playerNames", [])),
        batting_team=str(data.get("battingTeam", "")),
        bowling_team=str(data.get("bowlingTeam", "")),
        scores=dict(data.get("scores", {})),
        winner=data.get("winner"),
        result_type=data.get("resultType"),
        margin=int(data["margin"]) if data.get("margin") is not None else None,
        balls_remaining=(
            int(data["ballsRemaining"]) if data.get("ballsRemaining") is not None else None
        ),
        target=int(data["target"]) if data.get("target") is not None else None,
        result_text=data.get("resultText"),
        top_batter=data.get("topBatter"),
        top_bowler=data.get("topBowler"),
        best_partnership=data.get("bestPartnership"),
        most_productive_over=data.get("mostProductiveOver"),
        most_economical_bowler=data.get("mostEconomicalBowler"),
        facts=facts,
        highlights=(),
        turning_points=(),
        allowed_numbers=frozenset(str(x) for x in data.get("allowedNumbers", [])),
        allowed_milestones=frozenset(str(x) for x in data.get("allowedMilestones", [])),
    )


async def enqueue_summary_on_delivery(ctx: DeliveryContext) -> None:
    """Delivery hook: enqueue durable G2 summary job inside the ending delivery tx."""
    if not (ctx.innings_ended or ctx.cycle_completed):
        return
    balls = await intel_db.fetch_cycle_balls(ctx.tx, cycle_id=ctx.cycle_id, upto_seq=ctx.seq)
    st = ctx.state
    if st is None:
        stream = await live_db.read_stream(ctx.tx)
        if stream is None:
            return
        from krikbuzz.domain.cricket.deliveries import (
            DeliveryOutcome,
            DismissalKind,
            Extra,
            Wicket,
        )
        from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match

        setup = make_cycle_setup(ctx.cycle_no, stream.root_seed)
        st = start_match(setup).state
        for b in balls:
            inn = st.current_innings
            if inn.current_bowler_id != b.bowler_id:
                st = assign_bowler(st, b.bowler_id)
            wk_kind = DismissalKind(b.wicket_kind) if b.wicket_kind else None
            fielder = (
                setup.team(inn.bowling_team_id).keeper_id
                if wk_kind in (DismissalKind.CAUGHT, DismissalKind.RUN_OUT, DismissalKind.STUMPED)
                else None
            )
            wicket = Wicket(kind=wk_kind, fielder_id=fielder) if wk_kind else None
            outcome = DeliveryOutcome(
                extra=Extra(b.extra_type),
                bat_runs=b.runs_bat,
                extra_runs=b.extra_runs,
                wicket=wicket,
            )
            st = apply_delivery(st, outcome).state

    if ctx.innings_ended and ctx.innings_completed in (1, 2):
        bundle = build_summary_facts(
            st,
            balls,
            summary_type="innings",
            innings_no=ctx.innings_completed,
            source_seq=ctx.seq,
        )
        await intel_db.insert_summary_job(
            ctx.tx,
            cycle_id=ctx.cycle_id,
            summary_type="innings",
            innings=ctx.innings_completed,
            source_seq=ctx.seq,
            facts_bundle=bundle.to_dict(),
        )
    if ctx.cycle_completed:
        m_bundle = build_summary_facts(
            st, balls, summary_type="match", innings_no=0, source_seq=ctx.seq
        )
        await intel_db.insert_summary_job(
            ctx.tx,
            cycle_id=ctx.cycle_id,
            summary_type="match",
            innings=0,
            source_seq=ctx.seq,
            facts_bundle=m_bundle.to_dict(),
        )


class SummaryWorker:
    """Claims durable `innings_summaries` rows, calls LLM outside DB locks, falls back cleanly."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        router: LLMRouter,
        *,
        policy: str = "innings_and_match",
        max_tokens: int = 256,
        timeout_s: float = 8.0,
        max_attempts: int = 3,
        publisher: PublishCallback | None = None,
    ) -> None:
        self._sessions = sessions
        self._router = router
        self._policy = policy
        self._max_tokens = max_tokens
        self._timeout_s = max(1.0, timeout_s)
        self._max_attempts = max(1, min(max_attempts, 5))
        self._publisher = publisher
        self._wake = asyncio.Event()
        self.generated_count = 0
        self.fallback_count = 0
        self.rejection_count = 0

    def wake(self) -> None:
        self._wake.set()

    def set_publisher(self, publisher: PublishCallback | None) -> None:
        self._publisher = publisher

    def metrics(self) -> dict[str, Any]:
        return {
            "enabled": self._router.is_configured("summary"),
            "policy": self._policy,
            "generated": self.generated_count,
            "fallback": self.fallback_count,
            "validationRejections": self.rejection_count,
        }

    async def run(self) -> None:
        while True:
            try:
                processed = await self.step_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("summary_worker_error", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(2.0)
                continue
            if not processed:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=2.0)

    def _should_use_ai(self, summary_type: str) -> bool:
        if self._policy == "disabled":
            return False
        if self._policy == "match_only" and summary_type != "match":
            return False
        return self._router.is_configured("summary")

    async def step_once(self) -> int:
        async with self._sessions() as session, session.begin():
            jobs = await intel_db.claim_summary_jobs(session, limit=2)
        if not jobs:
            return 0
        for job in jobs:
            await self._process_one(job)
        return len(jobs)

    async def _process_one(self, job: intel_db.ClaimedSummaryJob) -> None:
        bundle = _bundle_from_dict(job.facts_bundle)
        det = render_deterministic_summary(bundle, language="en")

        if not self._should_use_ai(job.summary_type):
            await self._commit_result(
                job,
                status="fallback",
                headline=det["headline"],
                summary_text=det["summary"],
                highlights=det["highlights"],
                provider="deterministic",
                model="summary_template",
                validation_status="fallback_deterministic",
            )
            return

        payload = json.dumps(bundle.llm_payload(), separators=(",", ":"), ensure_ascii=False)
        try:
            resp = await self._router.generate_json(
                "summary",
                system_prompt=SUMMARY_SYSTEM_PROMPT,
                user_payload=payload,
                schema=SUMMARY_SCHEMA,
                schema_name="match_summary",
                max_tokens=self._max_tokens,
                temperature=0.2,
                timeout_s=self._timeout_s,
                max_retries=1,
            )
        except (
            LLMConfigError,
            LLMBudgetExceeded,
            LLMCircuitOpen,
            LLMMalformedResponse,
        ) as exc:
            log.info("summary_fallback", extra={"reason": type(exc).__name__})
            await self._commit_result(
                job,
                status="fallback",
                headline=det["headline"],
                summary_text=det["summary"],
                highlights=det["highlights"],
                provider="deterministic",
                model="summary_template",
                validation_status=f"fallback:{type(exc).__name__}",
            )
            return
        except (LLMTimeout, LLMUnavailable, LLMRateLimited, LLMSaturated) as exc:
            if job.attempts < self._max_attempts:
                async with self._sessions() as session, session.begin():
                    await intel_db.delay_summary(
                        session,
                        cycle_id=job.cycle_id,
                        summary_type=job.summary_type,
                        innings=job.innings,
                        claim_token=job.claim_token,
                        error_code=type(exc).__name__,
                        backoff_s=5.0 * job.attempts,
                    )
                return
            await self._commit_result(
                job,
                status="fallback",
                headline=det["headline"],
                summary_text=det["summary"],
                highlights=det["highlights"],
                provider="deterministic",
                model="summary_template",
                validation_status=f"fallback:{type(exc).__name__}",
            )
            return

        ok, validated, reason = validate_summary_output(
            resp.data, bundle, require_three_highlights=True
        )
        if not ok or validated is None:
            self.rejection_count += 1
            log.info("summary_validation_rejected", extra={"reason": reason, "cycle": job.cycle_no})
            await self._commit_result(
                job,
                status="fallback",
                headline=det["headline"],
                summary_text=det["summary"],
                highlights=det["highlights"],
                provider="deterministic",
                model="summary_template",
                validation_status=f"rejected:{reason}",
            )
            return

        await self._commit_result(
            job,
            status="ready",
            headline=validated["headline"],
            summary_text=validated["summary"],
            highlights=validated["highlights"],
            provider=resp.provider,
            model=resp.model,
            validation_status="validated",
        )

    async def _commit_result(
        self,
        job: intel_db.ClaimedSummaryJob,
        *,
        status: str,
        headline: str,
        summary_text: str,
        highlights: list[dict[str, str]],
        provider: str,
        model: str,
        validation_status: str,
    ) -> None:
        frame = summary_frame(
            cycle_no=job.cycle_no,
            summary_type=job.summary_type,
            innings=job.innings,
            status=status,
            headline=headline,
            highlights=highlights,
        )
        async with self._sessions() as session, session.begin():
            oid = await intel_db.finalize_summary(
                session,
                cycle_id=job.cycle_id,
                summary_type=job.summary_type,
                innings=job.innings,
                claim_token=job.claim_token,
                status=status,
                headline=headline,
                summary_text=summary_text,
                highlights=highlights,
                provider=provider,
                model=model,
                validation_status=validation_status,
                outbox_frame=frame,
            )
        if oid is not None:
            if status == "ready":
                self.generated_count += 1
            else:
                self.fallback_count += 1
            if self._publisher is not None:
                await self._publisher([(oid, frame)])
