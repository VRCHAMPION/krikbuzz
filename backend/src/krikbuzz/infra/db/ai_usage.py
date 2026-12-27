"""Durable PostgreSQL repository for AI usage roll-ups and atomic budget reservations.

Never stores raw prompts, user questions, chat messages, API keys, or headers.
All monetary calculations use exact `Decimal` arithmetic (`ROUND_HALF_UP` to 6 decimal places).
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_MICRO_USD = Decimal("0.000001")
_ONE_MILLION = Decimal("1000000")
_ZERO = Decimal("0.000000")


def compute_cost_usd(
    *,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    price_input_per_mtok: Decimal,
    price_cached_per_mtok: Decimal,
    price_output_per_mtok: Decimal,
    price_reasoning_per_mtok: Decimal,
    reasoning_included_in_output: bool = True,
) -> Decimal:
    """Compute exact estimated cost in USD from token counts and per-million-token prices.

    OpenAI/Azure Chat Completions v1 reports `cached_tokens` inside `prompt_tokens` and
    `reasoning_tokens` inside `completion_tokens`. Set `reasoning_included_in_output=False`
    only for providers that bill/report reasoning tokens separately from `output_tokens`.
    """
    safe_in = max(0, input_tokens)
    safe_cached = max(0, min(cached_tokens, safe_in))
    billable_in = safe_in - safe_cached
    safe_out = max(0, output_tokens)
    safe_reason = max(0, reasoning_tokens)
    if reasoning_included_in_output:
        safe_reason = min(safe_reason, safe_out)
        billable_out = safe_out - safe_reason
    else:
        billable_out = safe_out
    cached_rate = price_cached_per_mtok if price_cached_per_mtok > 0 else price_input_per_mtok
    reason_rate = (
        price_reasoning_per_mtok if price_reasoning_per_mtok > 0 else price_output_per_mtok
    )
    total = (
        Decimal(billable_in) * price_input_per_mtok
        + Decimal(safe_cached) * cached_rate
        + Decimal(billable_out) * price_output_per_mtok
        + Decimal(safe_reason) * reason_rate
    ) / _ONE_MILLION
    return total.quantize(_MICRO_USD, rounding=ROUND_HALF_UP)


async def ensure_budget_state(session: AsyncSession) -> None:
    await session.execute(
        text("INSERT INTO ai_budget_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    )


async def lock_budget_state(session: AsyncSession) -> tuple[Decimal, Decimal]:
    await ensure_budget_state(session)
    row = (
        await session.execute(
            text(
                "SELECT total_spent_usd, total_reserved_usd "
                "FROM ai_budget_state WHERE id = 1 FOR UPDATE"
            )
        )
    ).one()
    return Decimal(row[0]), Decimal(row[1])


async def ensure_daily_row(
    session: AsyncSession,
    *,
    usage_date: date,
    provider: str,
    deployment: str,
    feature: str,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO ai_usage_daily (usage_date, provider, deployment, feature)
            VALUES (:d, :p, :dep, :f)
            ON CONFLICT (usage_date, provider, deployment, feature) DO NOTHING
            """
        ),
        {"d": usage_date, "p": provider, "dep": deployment, "f": feature},
    )


async def get_daily_totals(
    session: AsyncSession,
    *,
    usage_date: date,
    feature: str | None = None,
) -> dict[str, Any]:
    if feature is not None:
        row = (
            await session.execute(
                text(
                    """
                    SELECT
                      COALESCE(SUM(request_count), 0),
                      COALESCE(SUM(input_tokens), 0),
                      COALESCE(SUM(output_tokens), 0),
                      COALESCE(SUM(estimated_cost_usd), 0),
                      COALESCE(SUM(reserved_cost_usd), 0)
                    FROM ai_usage_daily
                    WHERE usage_date = :d AND feature = :f
                    """
                ),
                {"d": usage_date, "f": feature},
            )
        ).one()
    else:
        row = (
            await session.execute(
                text(
                    """
                    SELECT
                      COALESCE(SUM(request_count), 0),
                      COALESCE(SUM(input_tokens), 0),
                      COALESCE(SUM(output_tokens), 0),
                      COALESCE(SUM(estimated_cost_usd), 0),
                      COALESCE(SUM(reserved_cost_usd), 0)
                    FROM ai_usage_daily
                    WHERE usage_date = :d
                    """
                ),
                {"d": usage_date},
            )
        ).one()
    return {
        "requests": int(row[0]),
        "input_tokens": int(row[1]),
        "output_tokens": int(row[2]),
        "spent_usd": Decimal(row[3]),
        "reserved_usd": Decimal(row[4]),
    }


async def get_daily_group_totals(
    session: AsyncSession,
    *,
    usage_date: date,
    features: tuple[str, ...],
) -> dict[str, Any]:
    """Sum daily spend/reservations across a group of features (e.g. background vs interactive)."""
    if not features:
        return {"spent_usd": _ZERO, "reserved_usd": _ZERO}
    row = (
        await session.execute(
            text(
                """
                SELECT
                  COALESCE(SUM(estimated_cost_usd), 0),
                  COALESCE(SUM(reserved_cost_usd), 0)
                FROM ai_usage_daily
                WHERE usage_date = :d AND feature = ANY(:fs)
                """
            ),
            {"d": usage_date, "fs": list(features)},
        )
    ).one()
    return {
        "spent_usd": Decimal(row[0]),
        "reserved_usd": Decimal(row[1]),
    }


async def apply_reservation(
    session: AsyncSession,
    *,
    usage_date: date,
    provider: str,
    deployment: str,
    feature: str,
    reserved_usd: Decimal,
) -> None:
    await ensure_daily_row(
        session, usage_date=usage_date, provider=provider, deployment=deployment, feature=feature
    )
    await session.execute(
        text(
            """
            UPDATE ai_usage_daily
            SET request_count = request_count + 1,
                reserved_cost_usd = reserved_cost_usd + :r,
                updated_at = now()
            WHERE usage_date = :d AND provider = :p AND deployment = :dep AND feature = :f
            """
        ),
        {"d": usage_date, "p": provider, "dep": deployment, "f": feature, "r": reserved_usd},
    )
    await session.execute(
        text(
            """
            UPDATE ai_budget_state
            SET total_reserved_usd = total_reserved_usd + :r,
                updated_at = now()
            WHERE id = 1
            """
        ),
        {"r": reserved_usd},
    )


async def apply_settlement(
    session: AsyncSession,
    *,
    usage_date: date,
    provider: str,
    deployment: str,
    feature: str,
    reserved_usd: Decimal,
    actual_cost_usd: Decimal,
    succeeded: bool,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    retries: int,
) -> None:
    await ensure_daily_row(
        session, usage_date=usage_date, provider=provider, deployment=deployment, feature=feature
    )
    safe_cost = max(_ZERO, actual_cost_usd)
    await session.execute(
        text(
            """
            UPDATE ai_usage_daily
            SET success_count = success_count + :succ,
                failure_count = failure_count + :fail,
                retry_count = retry_count + :ret,
                input_tokens = input_tokens + :inp,
                cached_input_tokens = cached_input_tokens + :cac,
                output_tokens = output_tokens + :out,
                reasoning_tokens = reasoning_tokens + :rsn,
                estimated_cost_usd = estimated_cost_usd + :cost,
                reserved_cost_usd = GREATEST(0, reserved_cost_usd - :res),
                updated_at = now()
            WHERE usage_date = :d AND provider = :p AND deployment = :dep AND feature = :f
            """
        ),
        {
            "d": usage_date,
            "p": provider,
            "dep": deployment,
            "f": feature,
            "succ": 1 if succeeded else 0,
            "fail": 0 if succeeded else 1,
            "ret": max(0, retries),
            "inp": max(0, input_tokens),
            "cac": max(0, cached_tokens),
            "out": max(0, output_tokens),
            "rsn": max(0, reasoning_tokens),
            "cost": safe_cost,
            "res": max(_ZERO, reserved_usd),
        },
    )
    await session.execute(
        text(
            """
            UPDATE ai_budget_state
            SET total_spent_usd = total_spent_usd + :cost,
                total_reserved_usd = GREATEST(0, total_reserved_usd - :res),
                updated_at = now()
            WHERE id = 1
            """
        ),
        {"cost": safe_cost, "res": max(_ZERO, reserved_usd)},
    )


async def bump_daily_counter(
    session: AsyncSession,
    *,
    usage_date: date,
    provider: str,
    deployment: str,
    feature: str,
    column: str,
) -> None:
    if column not in {"fallback_count", "cache_hit_count"}:
        raise ValueError(f"Unsupported counter column: {column}")
    await ensure_daily_row(
        session, usage_date=usage_date, provider=provider, deployment=deployment, feature=feature
    )
    # Column name is validated against the fixed literal allowlist above.
    sql = (
        f"UPDATE ai_usage_daily SET {column} = {column} + 1, updated_at = now() "  # noqa: S608
        "WHERE usage_date = :d AND provider = :p AND deployment = :dep AND feature = :f"
    )
    await session.execute(
        text(sql), {"d": usage_date, "p": provider, "dep": deployment, "f": feature}
    )


async def fetch_usage_summary(session: AsyncSession, *, usage_date: date) -> dict[str, Any]:
    await ensure_budget_state(session)
    state_row = (
        await session.execute(
            text("SELECT total_spent_usd, total_reserved_usd FROM ai_budget_state WHERE id = 1")
        )
    ).one()
    daily_rows = (
        await session.execute(
            text(
                """
                SELECT feature, provider, deployment,
                       request_count, success_count, failure_count, fallback_count,
                       retry_count, cache_hit_count,
                       input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                       estimated_cost_usd, reserved_cost_usd
                FROM ai_usage_daily
                WHERE usage_date = :d
                ORDER BY feature, provider, deployment
                """
            ),
            {"d": usage_date},
        )
    ).all()
    today_spent = _ZERO
    today_reserved = _ZERO
    today_requests = 0
    today_in = 0
    today_out = 0
    by_feature: dict[str, dict[str, Any]] = {}
    rows_out: list[dict[str, Any]] = []
    for r in daily_rows:
        feat = str(r[0])
        prov = str(r[1])
        dep = str(r[2])
        req = int(r[3])
        succ = int(r[4])
        fail = int(r[5])
        fb = int(r[6])
        ret = int(r[7])
        cache = int(r[8])
        inp = int(r[9])
        cac_in = int(r[10])
        out = int(r[11])
        rsn = int(r[12])
        cost = Decimal(r[13])
        res = Decimal(r[14])
        today_requests += req
        today_in += inp
        today_out += out
        today_spent += cost
        today_reserved += res
        entry = {
            "feature": feat,
            "provider": prov,
            "deployment": dep,
            "requests": req,
            "successes": succ,
            "failures": fail,
            "fallbacks": fb,
            "retries": ret,
            "cacheHits": cache,
            "inputTokens": inp,
            "cachedInputTokens": cac_in,
            "outputTokens": out,
            "reasoningTokens": rsn,
            "estimatedCostUsd": str(cost.quantize(_MICRO_USD)),
            "reservedCostUsd": str(res.quantize(_MICRO_USD)),
        }
        rows_out.append(entry)
        agg = by_feature.get(feat)
        if agg is None:
            by_feature[feat] = {
                "requests": req,
                "successes": succ,
                "failures": fail,
                "fallbacks": fb,
                "retries": ret,
                "cacheHits": cache,
                "inputTokens": inp,
                "cachedInputTokens": cac_in,
                "outputTokens": out,
                "reasoningTokens": rsn,
                "estimatedCostUsd": cost,
                "reservedCostUsd": res,
                "providers": [f"{prov}:{dep}"],
            }
        else:
            agg["requests"] += req
            agg["successes"] += succ
            agg["failures"] += fail
            agg["fallbacks"] += fb
            agg["retries"] += ret
            agg["cacheHits"] += cache
            agg["inputTokens"] += inp
            agg["cachedInputTokens"] += cac_in
            agg["outputTokens"] += out
            agg["reasoningTokens"] += rsn
            agg["estimatedCostUsd"] += cost
            agg["reservedCostUsd"] += res
            agg["providers"].append(f"{prov}:{dep}")
    for agg in by_feature.values():
        agg["estimatedCostUsd"] = str(agg["estimatedCostUsd"].quantize(_MICRO_USD))
        agg["reservedCostUsd"] = str(agg["reservedCostUsd"].quantize(_MICRO_USD))
    return {
        "usageDate": usage_date.isoformat(),
        "requestsToday": today_requests,
        "inputTokensToday": today_in,
        "outputTokensToday": today_out,
        "estimatedCostTodayUsd": str(today_spent.quantize(_MICRO_USD)),
        "reservedCostTodayUsd": str(today_reserved.quantize(_MICRO_USD)),
        "totalEstimatedCostUsd": str(Decimal(state_row[0]).quantize(_MICRO_USD)),
        "totalReservedCostUsd": str(Decimal(state_row[1]).quantize(_MICRO_USD)),
        "byFeature": by_feature,
        "rows": rows_out,
    }
