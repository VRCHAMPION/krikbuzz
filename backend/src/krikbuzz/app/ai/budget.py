"""Atomic durable AI budget guard backed by PostgreSQL."""

import logging
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.config import Settings
from krikbuzz.infra.db import ai_usage
from krikbuzz.infra.db.engine import session_scope
from krikbuzz.infra.llm.base import LLMBudgetExceeded

log = logging.getLogger(__name__)

_SETTLED_IDS_MAX = 4096
_ZERO = Decimal("0.000000")


@dataclass(frozen=True, slots=True)
class BudgetPolicy:
    enabled: bool = True
    total_budget_usd: Decimal = Decimal("10.00")
    daily_budget_usd: Decimal = Decimal("0.25")
    emergency_reserve_usd: Decimal = Decimal("1.00")
    daily_interactive_reserve_usd: Decimal = Decimal("0")
    daily_background_budget_usd: Decimal = Decimal("0")
    daily_request_limit: int = 0
    daily_input_token_limit: int = 0
    daily_output_token_limit: int = 0
    commentary_daily_request_limit: int = 0
    moderation_daily_request_limit: int = 0
    ask_daily_request_limit: int = 0
    summary_daily_request_limit: int = 0
    price_input_per_mtok: Decimal = Decimal("0")
    price_cached_per_mtok: Decimal = Decimal("0")
    price_output_per_mtok: Decimal = Decimal("0")
    price_reasoning_per_mtok: Decimal = Decimal("0")

    @property
    def pricing_configured(self) -> bool:
        return self.price_input_per_mtok > 0 or self.price_output_per_mtok > 0

    def feature_daily_limit(self, feature: str) -> int:
        if feature == "commentary":
            return self.commentary_daily_request_limit
        if feature == "moderation":
            return self.moderation_daily_request_limit
        if feature == "ask":
            return self.ask_daily_request_limit
        if feature == "summary":
            return self.summary_daily_request_limit
        return 0

    @classmethod
    def from_settings(cls, settings: Settings) -> BudgetPolicy:
        return cls(
            enabled=settings.ai_budget_enabled,
            total_budget_usd=settings.ai_total_budget_usd,
            daily_budget_usd=settings.ai_daily_budget_usd,
            emergency_reserve_usd=settings.ai_emergency_reserve_usd,
            daily_interactive_reserve_usd=settings.ai_daily_interactive_reserve_usd,
            daily_background_budget_usd=settings.ai_daily_background_budget_usd,
            daily_request_limit=settings.ai_daily_request_limit,
            daily_input_token_limit=settings.ai_daily_input_token_limit,
            daily_output_token_limit=settings.ai_daily_output_token_limit,
            commentary_daily_request_limit=settings.ai_commentary_daily_budget,
            moderation_daily_request_limit=settings.ai_moderation_daily_request_limit,
            ask_daily_request_limit=settings.ai_ask_daily_request_limit,
            summary_daily_request_limit=settings.ai_summary_daily_budget,
            price_input_per_mtok=settings.ai_price_input_per_mtok,
            price_cached_per_mtok=settings.ai_price_cached_input_per_mtok,
            price_output_per_mtok=settings.ai_price_output_per_mtok,
            price_reasoning_per_mtok=settings.ai_price_reasoning_per_mtok,
        )


@dataclass(frozen=True, slots=True)
class BudgetReservation:
    token: uuid.UUID
    usage_date: date
    feature: str
    provider: str
    deployment: str
    est_input_tokens: int
    max_output_tokens: int
    reserved_usd: Decimal


class AIBudgetGuard:
    """Serializes reservations across instances using PostgreSQL `ai_budget_state` row lock.

    Locks are acquired and released BEFORE any LLM HTTP call; settlement releases the reservation
    and records actual token counts (or conservative estimates when billing is uncertain).
    """

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        policy: BudgetPolicy,
        *,
        today_fn: Callable[[], date] | None = None,
    ) -> None:
        self._sessions = sessions
        self.policy = policy
        self._today_fn = today_fn or (lambda: datetime.now(UTC).date())
        self._settled_tokens: OrderedDict[uuid.UUID, None] = OrderedDict()

    def _estimate(
        self,
        *,
        input_tokens: int,
        cached_tokens: int = 0,
        output_tokens: int,
        reasoning_tokens: int = 0,
    ) -> Decimal:
        if not self.policy.pricing_configured:
            return _ZERO
        return ai_usage.compute_cost_usd(
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            price_input_per_mtok=self.policy.price_input_per_mtok,
            price_cached_per_mtok=self.policy.price_cached_per_mtok,
            price_output_per_mtok=self.policy.price_output_per_mtok,
            price_reasoning_per_mtok=self.policy.price_reasoning_per_mtok,
        )

    async def reserve(
        self,
        *,
        feature: str,
        provider: str,
        deployment: str,
        est_input_tokens: int,
        max_output_tokens: int,
    ) -> BudgetReservation:
        today = self._today_fn()
        est_cost = (
            self._estimate(input_tokens=est_input_tokens, output_tokens=max_output_tokens)
            if self.policy.enabled
            else _ZERO
        )
        async with session_scope(self._sessions) as session:
            total_spent, total_reserved = await ai_usage.lock_budget_state(session)
            if self.policy.enabled:
                daily = await ai_usage.get_daily_totals(session, usage_date=today)
                if (
                    self.policy.daily_request_limit > 0
                    and daily["requests"] >= self.policy.daily_request_limit
                ):
                    raise LLMBudgetExceeded("Daily AI request limit reached")
                feat_limit = self.policy.feature_daily_limit(feature)
                if feat_limit > 0:
                    feat_daily = await ai_usage.get_daily_totals(
                        session, usage_date=today, feature=feature
                    )
                    if feat_daily["requests"] >= feat_limit:
                        raise LLMBudgetExceeded(f"Daily '{feature}' request limit reached")
                if (
                    self.policy.daily_input_token_limit > 0
                    and daily["input_tokens"] + est_input_tokens
                    > self.policy.daily_input_token_limit
                ):
                    raise LLMBudgetExceeded("Daily AI input token limit reached")
                if (
                    self.policy.daily_output_token_limit > 0
                    and daily["output_tokens"] + max_output_tokens
                    > self.policy.daily_output_token_limit
                ):
                    raise LLMBudgetExceeded("Daily AI output token limit reached")
                if self.policy.pricing_configured:
                    if (
                        self.policy.daily_budget_usd > 0
                        and daily["spent_usd"] + daily["reserved_usd"] + est_cost
                        > self.policy.daily_budget_usd
                    ):
                        raise LLMBudgetExceeded("Daily AI expenditure budget exhausted")
                    if feature in {"commentary", "summary"} and (
                        self.policy.daily_interactive_reserve_usd > 0
                        or self.policy.daily_background_budget_usd > 0
                    ):
                        bg_totals = await ai_usage.get_daily_group_totals(
                            session, usage_date=today, features=("commentary", "summary")
                        )
                        if (
                            self.policy.daily_background_budget_usd > 0
                            and bg_totals["spent_usd"] + bg_totals["reserved_usd"] + est_cost
                            > self.policy.daily_background_budget_usd
                        ):
                            raise LLMBudgetExceeded("Daily background AI allocation exhausted")
                        if (
                            self.policy.daily_budget_usd > 0
                            and self.policy.daily_interactive_reserve_usd > 0
                        ):
                            int_totals = await ai_usage.get_daily_group_totals(
                                session, usage_date=today, features=("moderation", "ask")
                            )
                            int_used = int_totals["spent_usd"] + int_totals["reserved_usd"]
                            reserve_left = max(
                                _ZERO, self.policy.daily_interactive_reserve_usd - int_used
                            )
                            bg_ceiling = max(_ZERO, self.policy.daily_budget_usd - reserve_left)
                            if daily["spent_usd"] + daily["reserved_usd"] + est_cost > bg_ceiling:
                                raise LLMBudgetExceeded(
                                    "Daily AI budget reserved for interactive moderation and Ask"
                                )
                    if self.policy.total_budget_usd > 0:
                        # Protect emergency reserve from background commentary so interactive
                        # moderation and Ask requests retain headroom.
                        cap = self.policy.total_budget_usd
                        if feature == "commentary":
                            cap = max(_ZERO, cap - self.policy.emergency_reserve_usd)
                        if total_spent + total_reserved + est_cost > cap:
                            raise LLMBudgetExceeded("Total AI expenditure allowance exhausted")
            await ai_usage.apply_reservation(
                session,
                usage_date=today,
                provider=provider,
                deployment=deployment,
                feature=feature,
                reserved_usd=est_cost,
            )
        return BudgetReservation(
            token=uuid.uuid4(),
            usage_date=today,
            feature=feature,
            provider=provider,
            deployment=deployment,
            est_input_tokens=est_input_tokens,
            max_output_tokens=max_output_tokens,
            reserved_usd=est_cost,
        )

    async def settle(
        self,
        reservation: BudgetReservation,
        *,
        succeeded: bool,
        input_tokens: int | None = None,
        cached_tokens: int | None = None,
        output_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        retries: int = 0,
        uncertain_billing: bool = False,
    ) -> None:
        if reservation.token in self._settled_tokens:
            return
        self._settled_tokens[reservation.token] = None
        while len(self._settled_tokens) > _SETTLED_IDS_MAX:
            self._settled_tokens.popitem(last=False)

        eff_in = (
            input_tokens
            if input_tokens is not None
            else (reservation.est_input_tokens if (succeeded or uncertain_billing) else 0)
        )
        eff_out = (
            output_tokens
            if output_tokens is not None
            else (reservation.max_output_tokens if (succeeded or uncertain_billing) else 0)
        )
        eff_cached = cached_tokens or 0
        eff_reason = reasoning_tokens or 0

        if not self.policy.pricing_configured:
            actual_cost = _ZERO
        elif (
            succeeded or uncertain_billing or input_tokens is not None or output_tokens is not None
        ):
            actual_cost = self._estimate(
                input_tokens=eff_in,
                cached_tokens=eff_cached,
                output_tokens=eff_out,
                reasoning_tokens=eff_reason,
            )
        else:
            actual_cost = _ZERO

        async with session_scope(self._sessions) as session:
            await ai_usage.apply_settlement(
                session,
                usage_date=reservation.usage_date,
                provider=reservation.provider,
                deployment=reservation.deployment,
                feature=reservation.feature,
                reserved_usd=reservation.reserved_usd,
                actual_cost_usd=actual_cost,
                succeeded=succeeded,
                input_tokens=eff_in,
                cached_tokens=eff_cached,
                output_tokens=eff_out,
                reasoning_tokens=eff_reason,
                retries=retries,
            )

    async def record_fallback(self, *, feature: str, provider: str, deployment: str) -> None:
        try:
            async with session_scope(self._sessions) as session:
                await ai_usage.bump_daily_counter(
                    session,
                    usage_date=self._today_fn(),
                    provider=provider,
                    deployment=deployment,
                    feature=feature,
                    column="fallback_count",
                )
        except Exception as exc:
            log.warning(
                "ai_fallback_counter_failed",
                extra={"feature": feature, "error_type": type(exc).__name__},
            )

    async def record_cache_hit(self, *, feature: str, provider: str, deployment: str) -> None:
        try:
            async with session_scope(self._sessions) as session:
                await ai_usage.bump_daily_counter(
                    session,
                    usage_date=self._today_fn(),
                    provider=provider,
                    deployment=deployment,
                    feature=feature,
                    column="cache_hit_count",
                )
        except Exception as exc:
            log.warning(
                "ai_cache_counter_failed",
                extra={"feature": feature, "error_type": type(exc).__name__},
            )

    async def status_snapshot(self) -> dict[str, Any]:
        today = self._today_fn()
        async with self._sessions() as session:
            summary = await ai_usage.fetch_usage_summary(session, usage_date=today)
        total_spent = Decimal(summary["totalEstimatedCostUsd"])
        remaining_total = (
            str(max(_ZERO, self.policy.total_budget_usd - total_spent))
            if self.policy.pricing_configured and self.policy.total_budget_usd > 0
            else None
        )
        return {
            "enabled": self.policy.enabled,
            "pricingConfigured": self.policy.pricing_configured,
            "note": (
                "Application estimate only; Azure invoice may differ due to rounding, "
                "retries, cached/reasoning token billing, and uncertain timeouts."
            ),
            "limits": {
                "totalBudgetUsd": str(self.policy.total_budget_usd),
                "dailyBudgetUsd": str(self.policy.daily_budget_usd),
                "emergencyReserveUsd": str(self.policy.emergency_reserve_usd),
                "dailyInteractiveReserveUsd": str(self.policy.daily_interactive_reserve_usd),
                "dailyBackgroundBudgetUsd": str(self.policy.daily_background_budget_usd),
                "dailyRequestLimit": self.policy.daily_request_limit,
                "dailyInputTokenLimit": self.policy.daily_input_token_limit,
                "dailyOutputTokenLimit": self.policy.daily_output_token_limit,
            },
            "remainingTotalUsd": remaining_total,
            **summary,
        }
