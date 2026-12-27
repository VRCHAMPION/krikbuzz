"""Regression tests for the hybrid commentary template library, compact payloads, and daily reserve."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.ai import AIBudgetGuard, BudgetPolicy
from krikbuzz.domain.commentary import (
    TEMPLATE_CATEGORIES,
    build_commentary_input,
    build_compact_commentary_input,
    build_deterministic_commentary,
    is_priority_delivery,
    priority_reasons,
    select_template_index,
    validate_batch_response,
    validate_commentary,
)
from krikbuzz.domain.cricket.teams import all_teams
from krikbuzz.infra.llm import LLMBudgetExceeded


def _ball(
    *,
    seq: int = 100,
    cycle: int = 1,
    innings: int = 1,
    over: int = 6,
    legal_in_over: int = 3,
    label: str = "6.3",
    is_legal: bool = True,
    runs_bat: int = 0,
    extra_type: str = "none",
    extra_runs: int = 0,
    boundary: int | None = None,
    is_free_hit: bool = False,
    wicket: dict[str, Any] | None = None,
    score_runs: int = 52,
    score_wickets: int = 2,
    legal_balls: int = 39,
    batter: str = "Mpho Sithole",
    non_striker: str = "Dev Iyengar",
    bowler: str = "Sam Wetherby",
    batter_runs_after: int = 24,
    target: int | None = None,
    innings_end: str | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "matchId": "demo",
        "seq": seq,
        "cycle": cycle,
        "innings": innings,
        "over": over,
        "ballInOver": legal_in_over,
        "legalBallsInOver": legal_in_over,
        "label": label,
        "isLegal": is_legal,
        "battingTeam": {"id": "mon", "code": "MON", "name": "Indus Monsoons"},
        "batter": {"id": "p1", "name": batter},
        "nonStriker": {"id": "p2", "name": non_striker},
        "bowler": {"id": "bw1", "name": bowler},
        "runsOffBat": runs_bat,
        "extras": {"type": extra_type, "runs": extra_runs},
        "totalRuns": runs_bat + extra_runs,
        "boundary": boundary,
        "isFreeHit": is_free_hit,
        "wicket": wicket,
        "scoreAfter": {
            "runs": score_runs,
            "wickets": score_wickets,
            "legalBalls": legal_balls,
            "overs": label,
        },
        "crease": {
            "striker": {"id": "p1", "name": batter, "runs": batter_runs_after, "balls": 16},
            "nonStriker": {"id": "p2", "name": non_striker, "runs": 18, "balls": 14},
        },
        "target": target,
        "inningsEnd": innings_end,
        "result": result,
    }


def _category_ball(
    category: str, batter: str = "Mpho Sithole", bowler: str = "Sam Wetherby"
) -> dict[str, Any]:
    if category == "dot":
        return _ball()
    if category == "single":
        return _ball(runs_bat=1, score_runs=53, batter_runs_after=25)
    if category == "double":
        return _ball(runs_bat=2, score_runs=54, batter_runs_after=26)
    if category == "triple":
        return _ball(runs_bat=3, score_runs=55, batter_runs_after=27)
    if category == "wide":
        return _ball(is_legal=False, extra_type="wide", extra_runs=1, score_runs=53)
    if category == "no_ball_pure":
        return _ball(is_legal=False, extra_type="no_ball", extra_runs=1, score_runs=53)
    if category == "no_ball_bat":
        return _ball(
            is_legal=False,
            runs_bat=2,
            extra_type="no_ball",
            extra_runs=1,
            score_runs=55,
            batter_runs_after=26,
        )
    if category == "bye":
        return _ball(extra_type="bye", extra_runs=1, score_runs=53)
    if category == "leg_bye":
        return _ball(extra_type="leg_bye", extra_runs=1, score_runs=53)
    if category == "four":
        return _ball(runs_bat=4, boundary=4, score_runs=56, batter_runs_after=28)
    if category == "six":
        return _ball(runs_bat=6, boundary=6, score_runs=58, batter_runs_after=30)
    if category == "wicket_credited":
        return _ball(
            score_wickets=3,
            wicket={
                "kind": "bowled",
                "playerOut": {"name": batter},
                "bowler": {"name": bowler},
                "fielder": None,
            },
        )
    if category == "wicket_run_out":
        return _ball(
            score_wickets=3,
            wicket={
                "kind": "run_out",
                "playerOut": {"name": batter},
                "bowler": None,
                "fielder": None,
            },
        )
    if category == "milestone":
        return _ball(runs_bat=2, score_runs=78, batter_runs_after=50)
    if category == "innings_end":
        return _ball(
            over=20,
            legal_in_over=6,
            label="20.0",
            legal_balls=120,
            innings_end="overs",
        )
    if category == "match_end":
        return _ball(
            innings=2,
            runs_bat=1,
            score_runs=155,
            target=155,
            batter_runs_after=32,
            result={"text": "Indus Monsoons won by 4 wickets"},
        )
    raise AssertionError(f"Unknown category: {category}")


def test_template_counts_and_uniqueness() -> None:
    assert len(TEMPLATE_CATEGORIES["dot"]) >= 100
    assert len(TEMPLATE_CATEGORIES["single"]) >= 100
    assert len(TEMPLATE_CATEGORIES["double"]) >= 75
    assert len(TEMPLATE_CATEGORIES["triple"]) >= 40
    assert len(TEMPLATE_CATEGORIES["wide"]) >= 40
    assert len(TEMPLATE_CATEGORIES["no_ball_pure"]) + len(TEMPLATE_CATEGORIES["no_ball_bat"]) >= 40
    assert len(TEMPLATE_CATEGORIES["bye"]) >= 25
    assert len(TEMPLATE_CATEGORIES["leg_bye"]) >= 25
    for cat, tpls in TEMPLATE_CATEGORIES.items():
        assert len(tpls) == len(set(tpls)), f"Duplicate template in category {cat}"


def test_every_template_passes_grounding_and_attribution_rules() -> None:
    for cat, tpls in TEMPLATE_CATEGORIES.items():
        batter = "Mpho Sithole"
        bowler = "Sam Wetherby"
        facts = build_commentary_input(_category_ball(cat, batter=batter, bowler=bowler))
        score = facts["scoreAfter"]
        wicket = facts.get("wicket")
        kind = (
            str(wicket.get("kind") or "out").replace("_", " ") if isinstance(wicket, dict) else ""
        )
        player_out = str(wicket.get("playerOut") or batter) if isinstance(wicket, dict) else batter
        for idx, tpl in enumerate(tpls):
            rendered = tpl.format(
                batter=batter.split()[-1],
                bowler=bowler.split()[-1],
                team=facts["battingTeam"],
                score=f"{score['runs']}/{score['wickets']}",
                wickets=str(score["wickets"]),
                over=facts["over"],
                label=facts["label"],
                runs=facts["totalRuns"],
                runs_bat=facts["runsOffBat"],
                extra_runs=facts["extraRuns"],
                run_word="run" if facts["totalRuns"] == 1 else "runs",
                extra_word="run" if facts["extraRuns"] == 1 else "runs",
                batter_runs=str(facts["batterRunsAfter"] or 0),
                player_out=player_out,
                kind=kind,
                result=str(facts.get("result") or ""),
                innings=facts["innings"],
            )
            assert "{" not in rendered and "}" not in rendered, f"Unresolved brace in {cat}[{idx}]"
            assert len(rendered) <= 160, f"Too long in {cat}[{idx}]: {len(rendered)}"
            if cat in ("wide", "bye", "leg_bye"):
                assert batter.split()[-1] not in rendered, (
                    f"Batter credit in {cat}[{idx}]: {rendered}"
                )
            if cat == "wicket_run_out":
                assert bowler.split()[-1] not in rendered, (
                    f"Bowler credit in {cat}[{idx}]: {rendered}"
                )
            ok, reason = validate_commentary(rendered, facts)
            assert ok, f"Template rejected in {cat}[{idx}] ({reason}): {rendered}"

    # Verify all 44 roster players cleanly pass dot, wide, and run-out templates.
    for team in all_teams():
        for player in team.players:
            bowler = "Sam Wetherby" if player.name != "Sam Wetherby" else "Aarav Joshi"
            for cat in ("dot", "wide", "wicket_run_out"):
                facts = build_commentary_input(
                    _category_ball(cat, batter=player.name, bowler=bowler)
                )
                line = build_deterministic_commentary(facts)
                ok, reason = validate_commentary(line, facts)
                assert ok, f"Roster player {player.name} rejected on {cat} ({reason}): {line}"


def test_non_boundary_four_and_missing_batter_runs_stay_grounded() -> None:
    non_boundary = build_commentary_input(_ball(runs_bat=4, boundary=None, score_runs=56))
    line = build_deterministic_commentary(non_boundary)
    assert "four" not in line.lower()
    assert "boundary" not in line.lower()
    ok, reason = validate_commentary(line, non_boundary)
    assert ok, f"Rejected non-boundary 4 ({reason}): {line}"

    # No batterRunsAfter (e.g. non-striker / missing crease) must never substitute 0.
    facts = build_commentary_input(_ball(runs_bat=1, score_runs=53))
    facts["batterRunsAfter"] = None
    for seq in range(30):
        facts["seq"] = seq
        txt = build_deterministic_commentary(facts)
        ok, reason = validate_commentary(txt, facts)
        assert ok, f"Rejected missing batterRunsAfter ({reason}): {txt}"

    # Wide boundary and bye boundary must NOT credit the batter or trip on "Wd"/"Nb" labels.
    wide_4 = build_commentary_input(
        _ball(
            label="5.2 Wd",
            is_legal=False,
            extra_type="wide",
            extra_runs=5,
            boundary=4,
            score_runs=57,
        )
    )
    wide_line = build_deterministic_commentary(wide_4)
    assert "Sithole" not in wide_line
    assert validate_commentary(wide_line, wide_4) == (True, None)

    bye_4 = build_commentary_input(_ball(extra_type="bye", extra_runs=4, boundary=4, score_runs=56))
    bye_line = build_deterministic_commentary(bye_4)
    assert "Sithole" not in bye_line
    assert validate_commentary(bye_line, bye_4) == (True, None)

    nb_4 = build_commentary_input(
        _ball(
            label="18.3 Nb",
            is_legal=False,
            runs_bat=4,
            extra_type="no_ball",
            extra_runs=1,
            boundary=4,
            score_runs=57,
        )
    )
    nb_line = build_deterministic_commentary(nb_4)
    assert "no-ball" in nb_line.lower()
    assert validate_commentary(nb_line, nb_4) == (True, None)

    # Verbatim match result margins pass while forged per-ball run counts remain rejected.
    end_facts = build_commentary_input(
        _ball(
            innings=2,
            runs_bat=1,
            score_runs=155,
            target=155,
            result={"text": "Indus Monsoons won by 55 runs"},
        )
    )
    end_line = build_deterministic_commentary(end_facts)
    assert validate_commentary(end_line, end_facts) == (True, None)
    ok_forged, reason_forged = validate_commentary(
        "Sithole adds 55 runs. Indus Monsoons won by 55 runs", end_facts
    )
    assert ok_forged is False and reason_forged == "wrong_runs"


def test_select_template_index_zero_repeats_and_cross_process_determinism() -> None:
    for cat in ("dot", "single", "wide", "bye"):
        count = len(TEMPLATE_CATEGORIES[cat])
        first_cycle = [
            select_template_index(
                category=cat, count=count, seq=s, match_id="demo", cycle=2, innings=1
            )
            for s in range(count)
        ]
        assert len(set(first_cycle)) == count
        boundary_next = select_template_index(
            category=cat, count=count, seq=count, match_id="demo", cycle=2, innings=1
        )
        assert boundary_next != first_cycle[-1]

    src_dir = str(Path(__file__).resolve().parents[2] / "src")
    base_env = {**os.environ, "PYTHONPATH": src_dir}
    probe = (
        "from krikbuzz.domain.commentary import select_template_index; "
        "print([select_template_index(category='dot', count=105, seq=s, match_id='demo', cycle=7, innings=2) "
        "for s in range(12)])"
    )
    out1 = subprocess.check_output(  # noqa: S603
        [sys.executable, "-c", probe],
        env={**base_env, "PYTHONHASHSEED": "1"},
        text=True,
    ).strip()
    out2 = subprocess.check_output(  # noqa: S603
        [sys.executable, "-c", probe],
        env={**base_env, "PYTHONHASHSEED": "42"},
        text=True,
    ).strip()
    assert out1 == out2


def test_priority_reasons_milestones_and_dead_rubber_filtering() -> None:
    # Routine single crossing 50 and 100 triggers milestone priority even without boundary.
    assert "milestone_50" in priority_reasons(_ball(runs_bat=1, batter_runs_after=50))
    assert "milestone_100" in priority_reasons(_ball(runs_bat=2, batter_runs_after=101))
    assert priority_reasons(_ball(runs_bat=1, batter_runs_after=51)) == ()

    # Multi-reason balls deduplicate cleanly as a single priority delivery.
    combo = _ball(
        runs_bat=6,
        boundary=6,
        legal_in_over=6,
        is_legal=True,
        batter_runs_after=54,
        innings_end="overs",
    )
    reasons = priority_reasons(combo)
    assert {"six", "milestone_50", "end_of_over", "innings_end"}.issubset(set(reasons))
    assert is_priority_delivery(combo) is True

    # Competitive chase (including existing 15 off 30 regression) qualifies; dead rubber skips.
    assert "close_chase" in priority_reasons(_ball(target=100, score_runs=85, legal_balls=90))
    assert "close_chase" in priority_reasons(_ball(target=180, score_runs=162, legal_balls=114))
    assert "close_chase" in priority_reasons(_ball(target=150, score_runs=144, legal_balls=60))
    assert (
        priority_reasons(_ball(target=200, score_runs=175, legal_balls=114, legal_in_over=2)) == ()
    )


def test_compact_input_and_dual_schema_batch_validation() -> None:
    p1 = _ball(
        seq=701,
        runs_bat=4,
        boundary=4,
        score_runs=56,
        is_free_hit=True,
        batter_runs_after=52,
        extra_type="no_ball",
        extra_runs=1,
        is_legal=False,
    )
    f1 = build_commentary_input(p1)
    c1 = build_compact_commentary_input(f1)
    assert c1["s"] == 701
    assert c1["bat"] == "Sithole"
    assert c1["bowl"] == "Wetherby"
    assert "b" not in c1 and "bw" not in c1
    assert c1["bd"] == 4
    assert c1["fh"] == 1
    assert c1["ex"] == "no_ball:1"
    assert c1["br"] == 52

    f2 = build_commentary_input(_ball(seq=702, runs_bat=0, score_runs=56))
    valid, invalid = validate_batch_response(
        {
            "items": [
                {"s": 701, "c": "Four for Sithole off Wetherby on a no-ball!"},
                {"seq": 702, "commentary": "Wetherby keeps Sithole scoreless."},
            ]
        },
        [701, 702],
        {701: f1, 702: f2},
    )
    assert valid == {
        701: "Four for Sithole off Wetherby on a no-ball!",
        702: "Wetherby keeps Sithole scoreless.",
    }
    assert invalid == {}

    # Duplicate / missing / unexpected sequence protection remains strict on compact keys.
    valid2, invalid2 = validate_batch_response(
        {
            "items": [
                {"s": 701, "c": "A."},
                {"s": 701, "c": "B."},
                {"s": 999, "c": "Unexpected."},
            ]
        },
        [701, 702],
        {701: f1, 702: f2},
    )
    assert valid2 == {}
    assert invalid2 == {701: "duplicate_seq", 702: "missing_item"}


async def _reset_ai_budget(session_factory: async_sessionmaker[Any]) -> None:
    async with session_factory() as s, s.begin():
        await s.execute(text("DELETE FROM ai_usage_daily"))
        await s.execute(
            text(
                "UPDATE ai_budget_state SET total_spent_usd = 0, total_reserved_usd = 0 "
                "WHERE id = 1"
            )
        )


@pytest.mark.db
async def test_daily_interactive_reserve_background_cap_concurrency_and_rollover(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _reset_ai_budget(sessions)
    current_day = [date(2026, 12, 27)]
    policy = BudgetPolicy(
        enabled=True,
        total_budget_usd=Decimal("40.00"),
        daily_budget_usd=Decimal("1.00"),
        emergency_reserve_usd=Decimal("1.00"),
        daily_interactive_reserve_usd=Decimal("0.20"),
        daily_background_budget_usd=Decimal("0.80"),
        price_input_per_mtok=Decimal("1.00"),
        price_output_per_mtok=Decimal("1.00"),
    )
    guard = AIBudgetGuard(sessions, policy, today_fn=lambda: current_day[0])

    # Each call estimates $0.200000 -> background (commentary/summary) allows exactly 4 ($0.80).
    async def try_bg(feature: str) -> Any:
        try:
            return await guard.reserve(
                feature=feature,
                provider="azure_openai",
                deployment="gpt-oss-120b",
                est_input_tokens=100_000,
                max_output_tokens=100_000,
            )
        except LLMBudgetExceeded:
            return None

    bg_results = await asyncio.gather(
        try_bg("commentary"),
        try_bg("commentary"),
        try_bg("summary"),
        try_bg("commentary"),
        try_bg("commentary"),
        try_bg("summary"),
    )
    granted_bg = [r for r in bg_results if r is not None]
    assert len(granted_bg) == 4
    for r in granted_bg:
        await guard.settle(r, succeeded=True, input_tokens=100_000, output_tokens=100_000)

    # Background is now blocked, while interactive moderation and ask retain $0.20 headroom!
    with pytest.raises(LLMBudgetExceeded):
        await guard.reserve(
            feature="commentary",
            provider="azure_openai",
            deployment="gpt-oss-120b",
            est_input_tokens=1_000,
            max_output_tokens=0,
        )
    mod_res = await guard.reserve(
        feature="moderation",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=0,
    )
    await guard.settle(mod_res, succeeded=True, input_tokens=100_000, output_tokens=0)
    ask_res = await guard.reserve(
        feature="ask",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=0,
    )
    await guard.settle(ask_res, succeeded=True, input_tokens=100_000, output_tokens=0)

    # Now full $1.00 daily cap is exhausted for everyone.
    with pytest.raises(LLMBudgetExceeded):
        await guard.reserve(
            feature="ask",
            provider="azure_openai",
            deployment="gpt-oss-120b",
            est_input_tokens=1_000,
            max_output_tokens=0,
        )

    # UTC day rollover resets daily allowance cleanly; interactive pre-spend reduces reserve_left.
    current_day[0] = date(2026, 12, 28)
    int_first = await guard.reserve(
        feature="moderation",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=0,
    )
    await guard.settle(int_first, succeeded=True, input_tokens=100_000, output_tokens=0)
    # With $0.10 interactive used, reserve_left=$0.10 -> daily ceiling for bg = $0.90 total;
    # bg_cap=$0.80 still limits background to $0.80 (4 x $0.20), leaving $0.10 interactive room!
    bg_next = await asyncio.gather(*(try_bg("commentary") for _ in range(5)))
    granted_next = [r for r in bg_next if r is not None]
    assert len(granted_next) == 4
    for r in granted_next:
        await guard.settle(r, succeeded=True, input_tokens=100_000, output_tokens=100_000)

    # Default policy (reserve=0, bg_cap=0) remains backward-compatible and allows full daily cap.
    current_day[0] = date(2026, 12, 29)
    # Reserve-only policy (bg_cap=0, interactive_reserve=$0.20): interactive pre-spend of $0.10
    # reduces remaining reserve to $0.10, so background can spend $0.90 (leaving $0.10 reserve).
    reserve_only = AIBudgetGuard(
        sessions,
        BudgetPolicy(
            enabled=True,
            total_budget_usd=Decimal("40.00"),
            daily_budget_usd=Decimal("1.00"),
            emergency_reserve_usd=Decimal("1.00"),
            daily_interactive_reserve_usd=Decimal("0.20"),
            daily_background_budget_usd=Decimal("0"),
            price_input_per_mtok=Decimal("1.00"),
            price_output_per_mtok=Decimal("1.00"),
        ),
        today_fn=lambda: current_day[0],
    )
    pre_ask = await reserve_only.reserve(
        feature="ask",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=0,
    )
    await reserve_only.settle(pre_ask, succeeded=True, input_tokens=100_000, output_tokens=0)
    bg_ro = await asyncio.gather(
        *(
            reserve_only.reserve(
                feature="commentary",
                provider="azure_openai",
                deployment="gpt-oss-120b",
                est_input_tokens=100_000,
                max_output_tokens=100_000,
            )
            for _ in range(4)
        )
    )
    for r in bg_ro:
        await reserve_only.settle(r, succeeded=True, input_tokens=100_000, output_tokens=100_000)
    with pytest.raises(LLMBudgetExceeded):
        await reserve_only.reserve(
            feature="commentary",
            provider="azure_openai",
            deployment="gpt-oss-120b",
            est_input_tokens=100_000,
            max_output_tokens=0,
        )
    final_mod = await reserve_only.reserve(
        feature="moderation",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=0,
    )
    await reserve_only.settle(final_mod, succeeded=True, input_tokens=100_000, output_tokens=0)

    current_day[0] = date(2026, 12, 30)
    compat_guard = AIBudgetGuard(
        sessions,
        BudgetPolicy(
            enabled=True,
            total_budget_usd=Decimal("40.00"),
            daily_budget_usd=Decimal("1.00"),
            emergency_reserve_usd=Decimal("1.00"),
            price_input_per_mtok=Decimal("1.00"),
            price_output_per_mtok=Decimal("1.00"),
        ),
        today_fn=lambda: current_day[0],
    )
    compat_res = await asyncio.gather(
        *(
            compat_guard.reserve(
                feature="commentary",
                provider="azure_openai",
                deployment="gpt-oss-120b",
                est_input_tokens=100_000,
                max_output_tokens=100_000,
            )
            for _ in range(5)
        )
    )
    assert len(compat_res) == 5
    for r in compat_res:
        await compat_guard.settle(r, succeeded=True, input_tokens=100_000, output_tokens=100_000)

    # Lifetime cap ($40) minus emergency reserve ($1) blocks background commentary at $39.00
    # even on a fresh UTC day while interactive moderation/ask still work up to $40.00.
    await _reset_ai_budget(sessions)
    current_day[0] = date(2026, 12, 31)
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE ai_budget_state SET total_spent_usd = 38.80, total_reserved_usd = 0 "
                "WHERE id = 1"
            )
        )
    life_ok = await guard.reserve(
        feature="commentary",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=100_000,
    )
    await guard.settle(life_ok, succeeded=True, input_tokens=100_000, output_tokens=100_000)
    with pytest.raises(LLMBudgetExceeded):
        await guard.reserve(
            feature="commentary",
            provider="azure_openai",
            deployment="gpt-oss-120b",
            est_input_tokens=1_000,
            max_output_tokens=0,
        )
    # Interactive calls can spend the remaining $1.00 emergency reserve up to $40.00, then stop.
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE ai_budget_state SET total_spent_usd = 39.80, total_reserved_usd = 0 "
                "WHERE id = 1"
            )
        )
    final_ask = await guard.reserve(
        feature="ask",
        provider="azure_openai",
        deployment="gpt-oss-120b",
        est_input_tokens=100_000,
        max_output_tokens=100_000,
    )
    await guard.settle(final_ask, succeeded=True, input_tokens=100_000, output_tokens=100_000)
    with pytest.raises(LLMBudgetExceeded):
        await guard.reserve(
            feature="moderation",
            provider="azure_openai",
            deployment="gpt-oss-120b",
            est_input_tokens=1_000,
            max_output_tokens=0,
        )
    await _reset_ai_budget(sessions)


def test_template_substitutions_cover_entities_runs_wickets_and_score() -> None:
    dot_f = build_commentary_input(
        _category_ball("dot", batter="Mpho Sithole", bowler="Sam Wetherby")
    )
    single_f = build_commentary_input(
        _category_ball("single", batter="Mpho Sithole", bowler="Sam Wetherby")
    )
    double_f = build_commentary_input(
        _category_ball("double", batter="Mpho Sithole", bowler="Sam Wetherby")
    )
    wkt_f = build_commentary_input(
        _category_ball("wicket_credited", batter="Mpho Sithole", bowler="Sam Wetherby")
    )
    # Ensure templates substitute real facts cleanly without invented cricket descriptions.
    for facts, expected_any in (
        (dot_f, ("Sithole", "Wetherby", "52/2", "dot")),
        (single_f, ("Sithole", "Wetherby", "53/2", "1", "one")),
        (double_f, ("Sithole", "Wetherby", "54/2", "2", "two")),
        (wkt_f, ("Mpho Sithole", "bowled", "Wetherby", "52/3")),
    ):
        for seq in range(5):
            facts["seq"] = seq
            line = build_deterministic_commentary(facts)
            assert "{" not in line and "}" not in line
            assert any(tok in line for tok in expected_any), f"Missing expected fact in: {line}"
            assert validate_commentary(line, facts) == (True, None)


def test_routine_dots_singles_doubles_stay_non_priority_unless_high_impact() -> None:
    assert priority_reasons(_ball(runs_bat=0, legal_in_over=2)) == ()
    assert priority_reasons(_ball(runs_bat=1, legal_in_over=3)) == ()
    assert priority_reasons(_ball(runs_bat=2, legal_in_over=4)) == ()
    assert is_priority_delivery(_ball(runs_bat=0, legal_in_over=2)) is False
    assert is_priority_delivery(_ball(runs_bat=1, legal_in_over=3)) is False
    assert is_priority_delivery(_ball(runs_bat=2, legal_in_over=4)) is False
    # Routine runs only escalate when genuinely high-impact.
    assert "milestone_50" in priority_reasons(
        _ball(runs_bat=1, batter_runs_after=50, legal_in_over=3)
    )
    assert "end_of_over" in priority_reasons(_ball(runs_bat=0, legal_in_over=6, is_legal=True))
    assert "close_chase" in priority_reasons(
        _ball(runs_bat=2, target=120, score_runs=116, legal_balls=110)
    )


def test_cli_preflight_exposes_daily_reserve_without_secrets(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json
    import secrets

    from krikbuzz.cli import ai_preflight
    from tests.conftest import make_settings

    dummy_key = secrets.token_urlsafe(24)
    settings = make_settings(
        ai_provider="azure_openai",
        azure_openai_endpoint="https://example.invalid",
        azure_openai_deployment="gpt-oss-120b",
        azure_openai_api_key=dummy_key,
        ai_total_budget_usd=Decimal("40.00"),
        ai_daily_budget_usd=Decimal("1.00"),
        ai_emergency_reserve_usd=Decimal("1.00"),
        ai_daily_background_budget_usd=Decimal("0.80"),
        ai_daily_interactive_reserve_usd=Decimal("0.20"),
    )
    assert ai_preflight(settings) == 0
    preflight_raw = capsys.readouterr().out
    assert dummy_key not in preflight_raw
    preflight = json.loads(preflight_raw)
    assert preflight["dailyBackgroundBudgetUsd"] == "0.80"
    assert preflight["dailyInteractiveReserveUsd"] == "0.20"
    assert preflight["totalBudgetUsd"] == "40.00"
    assert preflight["dailyBudgetUsd"] == "1.00"
    assert preflight["emergencyReserveUsd"] == "1.00"


@pytest.mark.db
async def test_cli_compact_smoke_test_mocked(
    live_database: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json

    from krikbuzz.cli import ai_smoke_test
    from krikbuzz.infra.llm import FeatureSlot, LLMResponse, LLMRouter
    from tests.conftest import make_settings

    settings = make_settings(
        database_url=live_database,
        ai_provider="azure_openai",
        azure_openai_endpoint="https://example.invalid",
        azure_openai_deployment="gpt-oss-120b",
        azure_openai_auth_mode="managed_identity",
        ai_total_budget_usd=Decimal("40.00"),
        ai_daily_budget_usd=Decimal("1.00"),
        ai_emergency_reserve_usd=Decimal("1.00"),
        ai_daily_background_budget_usd=Decimal("0.80"),
        ai_daily_interactive_reserve_usd=Decimal("0.20"),
    )
    seen_payloads: dict[str, str] = {}

    class _MockProvider:
        name = "azure_openai"
        model = "gpt-oss-120b"

        async def generate_json(self, **kwargs: Any) -> LLMResponse:
            seen_payloads[kwargs["schema_name"]] = kwargs["user_payload"]
            if kwargs["schema_name"] == "chat_moderation":
                return LLMResponse(
                    data={"decision": "allow", "category": "none", "confidence": 0.99},
                    provider=self.name,
                    model=self.model,
                    latency_ms=10,
                    input_tokens=40,
                    output_tokens=10,
                )
            items = json.loads(kwargs["user_payload"])
            assert "s" in items[0] and "seq" not in items[0] and items[0]["bd"] == 4
            return LLMResponse(
                data={"items": [{"s": items[0]["s"], "c": "Four for Iyengar off Wetherby!"}]},
                provider=self.name,
                model=self.model,
                latency_ms=15,
                input_tokens=120,
                output_tokens=20,
            )

        async def aclose(self) -> None:
            return None

    mock_router = LLMRouter(
        {
            "moderation": FeatureSlot(provider=_MockProvider(), semaphore=asyncio.Semaphore(1)),
            "commentary": FeatureSlot(provider=_MockProvider(), semaphore=asyncio.Semaphore(1)),
        }
    )
    monkeypatch.setattr("krikbuzz.infra.llm.build_llm_router", lambda _s: mock_router)
    assert await ai_smoke_test(settings, confirm_live=True) == 0
    smoke_out = json.loads(capsys.readouterr().out)
    assert smoke_out["results"]["moderation"]["ok"] is True
    assert smoke_out["results"]["commentary"]["ok"] is True
    assert "ball_commentary_batch" in seen_payloads
