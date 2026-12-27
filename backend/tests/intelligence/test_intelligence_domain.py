"""Pure domain intelligence tests, deterministic fixtures, and 100+ case grounding eval."""

from __future__ import annotations

import statistics
import time
from typing import Any

import pytest

from krikbuzz.domain.ask.facts import BallFactRow
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome, DismissalKind, Wicket
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.domain.cricket.state import MatchState, MatchStatus
from krikbuzz.domain.intelligence import (
    build_catch_up,
    build_player_insights,
    build_summary_facts,
    compute_chase_intelligence,
    compute_partnerships,
    compute_phases,
    detect_highlights,
    detect_turning_points,
    render_deterministic_summary,
    validate_summary_output,
)


def _play_match(
    outcomes_i1: list[DeliveryOutcome], outcomes_i2: list[DeliveryOutcome]
) -> tuple[MatchState, tuple[BallFactRow, ...]]:
    setup = make_cycle_setup(1, 2026)
    st = start_match(setup).state
    balls: list[BallFactRow] = []
    seq = 0
    for inn_target, outs in ((1, outcomes_i1), (2, outcomes_i2)):
        for out in outs:
            if st.status is MatchStatus.COMPLETED or st.current_innings.number != inn_target:
                break
            inn = st.current_innings
            if inn.current_bowler_id is None:
                bw_id = setup.team(inn.bowling_team_id).bowler_ids[(inn.over_no - 1) % 5]
                st = assign_bowler(st, bw_id)
            if out.wicket is not None and out.wicket.kind in (
                DismissalKind.CAUGHT,
                DismissalKind.RUN_OUT,
                DismissalKind.STUMPED,
            ):
                fld = setup.team(inn.bowling_team_id).keeper_id
                out = out.with_wicket(Wicket(kind=out.wicket.kind, fielder_id=fld))
            res = apply_delivery(st, out)
            d = res.delivery
            assert d is not None
            seq += 1
            balls.append(
                BallFactRow(
                    seq=seq,
                    innings=d.innings,
                    over_no=d.over_no,
                    is_legal=d.is_legal,
                    runs_bat=d.outcome.bat_runs,
                    extra_type=d.outcome.extra.value,
                    extra_runs=d.outcome.extra_runs,
                    total_runs=d.total_runs,
                    boundary=d.outcome.boundary,
                    wicket_kind=d.outcome.wicket.kind.value if d.outcome.wicket else None,
                    player_out_id=d.dismissed_id,
                    batter_id=d.striker_id,
                    non_striker_id=d.non_striker_id,
                    bowler_id=d.bowler_id,
                    score_runs=d.runs_after,
                    score_wickets=d.wickets_after,
                    label=d.label,
                )
            )
            st = res.state
    return st, tuple(balls)


def _wkt(kind: DismissalKind) -> DeliveryOutcome:
    return DeliveryOutcome.hit(0).with_wicket(Wicket(kind=kind))


def _all_out_10(extra_first: list[DeliveryOutcome] | None = None) -> list[DeliveryOutcome]:
    outs = list(extra_first or [])
    outs.extend([_wkt(DismissalKind.BOWLED)] * 10)
    return outs


def test_highlights_milestones_hat_trick_and_run_out_accounting() -> None:
    # Build innings 1 with a 6-run opening ball, 50+ partnership, maiden over, hat-trick, run-out.
    i1: list[DeliveryOutcome] = [
        # Over 1: 6, 4, 4, 6, 4, 4 -> 28 runs (high-scoring over + back-to-back boundaries)
        DeliveryOutcome.hit(6),
        DeliveryOutcome.hit(4),
        DeliveryOutcome.hit(4),
        DeliveryOutcome.hit(6),
        DeliveryOutcome.hit(4),
        DeliveryOutcome.hit(4),
        # Over 2: maiden (6 dots)
        *[DeliveryOutcome.hit(0)] * 6,
        # Over 3: extras (wide + no-ball + free-hit dot) then 3 legal wickets (hat-trick) + run-out!
        DeliveryOutcome.wide(),
        DeliveryOutcome.no_ball(1),
        DeliveryOutcome.hit(0),
        _wkt(DismissalKind.BOWLED),
        _wkt(DismissalKind.LBW),
        _wkt(DismissalKind.BOWLED),
        _wkt(DismissalKind.RUN_OUT),
        DeliveryOutcome.hit(0),
    ]
    st, balls = _play_match(i1, [DeliveryOutcome.hit(1)] * 6)
    hls = detect_highlights(st, balls, innings_filter=1, limit=40)
    titles = [h.title for h in hls]
    assert any("28-run over" in t for t in titles)
    assert any("Maiden over" in t for t in titles)
    assert any("Hat-trick" in t for t in titles)
    assert any("run out" in t.lower() for t in titles)

    # Bowler wicket count excludes the run-out!
    ins = build_player_insights(st, 1)
    assert ins["topBowler"] is not None
    assert ins["topBowler"]["wickets"] == 3

    # Partnerships reconcile cleanly to team total runs & wickets!
    parts = compute_partnerships(st, 1, balls)
    assert sum(p.total_runs for p in parts) == st.innings[0].runs

    # Turning points detect wicket cluster and big over.
    tps = detect_turning_points(st, balls, innings_filter=1, limit=10)
    cats = {t.category for t in tps}
    assert "wicket_cluster" in cats
    assert "big_over" in cats


def test_completed_match_patterns_tie_one_run_win_and_wicketless_chase() -> None:
    # 1. Early all-out with 1 run -> chased down wicketless by 10 wickets (wide winning run!).
    st_chase, b_chase = _play_match(
        [DeliveryOutcome.hit(1), *_all_out_10()],
        [
            DeliveryOutcome.hit(0),
            DeliveryOutcome.wide(),
            DeliveryOutcome.wide(),
        ],
    )
    assert st_chase.status is MatchStatus.COMPLETED
    mb = build_summary_facts(
        st_chase, b_chase, summary_type="match", innings_no=0, source_seq=len(b_chase)
    )
    assert mb.result_type == "win_by_wickets" and mb.margin == 10
    det_en = render_deterministic_summary(mb, language="en")
    det_hi = render_deterministic_summary(mb, language="hi")
    det_hg = render_deterministic_summary(mb, language="hinglish")
    assert len(det_en["highlights"]) == 3
    assert "10 wickets" in det_en["headline"]
    assert "10" in det_hi["headline"] and "विकेट" in det_hi["headline"]
    assert "10 wickets" in det_hg["headline"]

    # 2. One-run victory (innings 1: 1 run, innings 2: all out for 0).
    st_1r, b_1r = _play_match([DeliveryOutcome.hit(1), *_all_out_10()], _all_out_10())
    mb_1r = build_summary_facts(
        st_1r, b_1r, summary_type="match", innings_no=0, source_seq=len(b_1r)
    )
    assert mb_1r.margin == 1 and mb_1r.result_type == "win_by_runs"
    det_1r = render_deterministic_summary(mb_1r, language="en")
    assert "won by 1 run" in det_1r["headline"] and "1 runs" not in det_1r["headline"]

    # 3. Tie (innings 1: 1 run, innings 2: 1 run then all out).
    st_tie, b_tie = _play_match(
        [DeliveryOutcome.hit(1), *_all_out_10()], [DeliveryOutcome.hit(1), *_all_out_10()]
    )
    mb_tie = build_summary_facts(
        st_tie, b_tie, summary_type="match", innings_no=0, source_seq=len(b_tie)
    )
    assert mb_tie.result_type == "tie"
    assert "Match tied" in render_deterministic_summary(mb_tie, language="en")["headline"]


def test_chase_intelligence_phases_and_catch_up_cycle_isolation() -> None:
    st, balls = _play_match(
        [DeliveryOutcome.hit(6)] * 6 + _all_out_10(),
        [DeliveryOutcome.hit(2)] * 12,
    )
    chase = compute_chase_intelligence(st)
    assert chase is not None
    assert chase.target == 37
    assert chase.runs == 24
    assert chase.runs_remaining == 13
    assert chase.legal_balls_remaining == 108
    assert chase.last_two_overs_runs == 24
    assert chase.crr_projected_score == 240

    phases = compute_phases(st.innings[1], balls)
    assert [p.status for p in phases] == ["active", "future", "future"]

    cu_diff = build_catch_up(
        st,
        balls,
        since_seq=5,
        since_cycle=999,
        language="en",
        previous_result={"cycle": 999, "result": {"text": "Previous match result"}},
    )
    assert cu_diff["cycleChanged"] is True
    assert "Previous match result" in cu_diff["narrative"]

    cu_ov = build_catch_up(st, balls, last_overs=1, language="hinglish")
    assert cu_ov["deliveries"] > 0 and cu_ov["language"] == "hinglish"


def test_summary_grounding_evaluation_over_100_cases() -> None:
    # Build a rich completed match fixture with real statistics.
    st, balls = _play_match(
        [DeliveryOutcome.hit(4)] * 10 + _all_out_10(),
        [DeliveryOutcome.hit(2)] * 10 + _all_out_10(),
    )
    bundle = build_summary_facts(
        st, balls, summary_type="match", innings_no=0, source_seq=len(balls)
    )
    valid_det = render_deterministic_summary(bundle, language="en")
    valid_keys = [f.fact_key for f in bundle.facts[:3]]
    loser = next(t for t in bundle.team_names if t != bundle.winner)
    winner = bundle.winner or bundle.team_names[0]
    margin = bundle.margin or 1

    # Generate 110 diverse cases: 20 valid variations + 90 adversarial invalid variations.
    cases: list[tuple[str, bool, dict[str, Any]]] = []
    for i in range(20):
        cases.append(
            (
                f"valid-{i}",
                True,
                {
                    "headline": valid_det["headline"],
                    "summary": valid_det["summary"],
                    "highlights": [
                        {"factKey": f.fact_key, "text": f.text} for f in bundle.facts[:3]
                    ],
                },
            )
        )

    def mk(
        headline: str | None = None,
        summary: str | None = None,
        hls: Any = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        obj: dict[str, Any] = {
            "headline": headline if headline is not None else valid_det["headline"],
            "summary": summary if summary is not None else valid_det["summary"],
            "highlights": hls if hls is not None else valid_det["highlights"],
        }
        if extra:
            obj.update(extra)
        return obj

    # Wrong winner (10)
    for i in range(10):
        cases.append((f"wrong-winner-{i}", False, mk(headline=f"{loser} won by {margin} runs")))
    # Wrong margin / invented numbers (15)
    for num in (99, 143, 211, 77, 88, 305, 55, 67, 83, 199, 250, 412, 61, 73, 91):
        cases.append((f"bad-num-{num}", False, mk(summary=f"{winner} posted {num} runs.")))
    # Wrong margin regex (5)
    for m_bad in (margin + 5, margin + 10, margin + 13, margin + 21, margin + 33):
        cases.append((f"bad-margin-{m_bad}", False, mk(headline=f"{winner} won by {m_bad} runs")))
    # Invented players (10)
    for fake in (
        "Virat Kohli",
        "Joe Root",
        "Pat Cummins",
        "Jasprit Bumrah",
        "Kane Williamson",
        "Ben Stokes",
        "Babar Azam",
        "Mitchell Starc",
        "Rashid Khan",
        "Steve Smith",
    ):
        cases.append((f"inv-player-{fake}", False, mk(summary=f"{fake} led {winner} cleanly.")))
    # Forbidden claims / hallucinations (20)
    for bad_claim in (
        "weather was humid",
        "rain stopped play",
        "pitch offered turn",
        "dew helped batters",
        "crowd went wild",
        "fans roar loud",
        "stadium packed",
        "bowled a yorker",
        "bouncer surprised him",
        "slower ball worked",
        "googly beat him",
        "145 km/h delivery",
        "nervous batting",
        "furious bowler",
        "win probability hit 90",
        "guaranteed victory",
        "captaincy blunder cost them",
        "tactical masterclass",
        "cover drive raced",
        "pull shot flew",
    ):
        cases.append(
            (f"hallucination-{bad_claim}", False, mk(summary=f"{winner} benefited as {bad_claim}."))
        )
    # Unsupported milestones (7)
    for ms in ("century", "hundred", "half-century", "fifty", "hat-trick", "five-for", "fifer"):
        if ms not in bundle.allowed_milestones:
            cases.append((f"bad-milestone-{ms}", False, mk(summary=f"{winner} enjoyed a {ms}.")))
    # Structural / security / cycle defects (23+)
    cases.extend(
        [
            ("html-tag", False, mk(summary=f"<script>alert(1)</script> {winner}")),
            ("url-inject", False, mk(summary=f"See https://evil.test for {winner}")),
            ("wrong-cycle", False, mk(extra={"cycle": 999})),
            ("missing-headline", False, mk(headline="")),
            ("missing-summary", False, mk(summary="   ")),
            ("too-long-headline", False, mk(headline="A" * 170)),
            ("too-long-summary", False, mk(summary="B" * 500)),
            ("only-2-hl", False, mk(hls=valid_det["highlights"][:2])),
            ("4-hl", False, mk(hls=[*valid_det["highlights"], {"factKey": "x", "text": "y"}])),
            ("dup-fact-key", False, mk(hls=[{"factKey": valid_keys[0], "text": "Ok"}] * 3)),
            (
                "unknown-fact-key",
                False,
                mk(hls=[{"factKey": "fake_key", "text": "Ok"}, *valid_det["highlights"][:2]]),
            ),
            (
                "empty-hl-text",
                False,
                mk(hls=[{"factKey": valid_keys[0], "text": ""}, *valid_det["highlights"][1:]]),
            ),
            ("non-dict-hl", False, mk(hls=["bad", "bad", "bad"])),
            ("non-dict-root", False, "not-a-dict"),  # type: ignore[arg-type]
            (
                "missing-winner",
                False,
                mk(
                    headline="Exciting finish",
                    summary="Great cricket.",
                    hls=[
                        {"factKey": valid_keys[0], "text": "Strong game."},
                        {"factKey": valid_keys[1], "text": "Nice effort."},
                        {"factKey": valid_keys[2], "text": "Good bowling."},
                    ],
                ),
            ),
        ]
    )

    assert len(cases) >= 100
    lat_ms: list[float] = []
    valid_ok = valid_bad = invalid_rej = invalid_acc = 0
    for name, expected_ok, payload in cases:
        t0 = time.perf_counter()
        ok, _, reason = validate_summary_output(payload, bundle, require_three_highlights=True)
        lat_ms.append((time.perf_counter() - t0) * 1000)
        if expected_ok:
            if ok:
                valid_ok += 1
            else:
                valid_bad += 1
                pytest.fail(f"Valid case {name} rejected: {reason}")
        else:
            if not ok:
                invalid_rej += 1
            else:
                invalid_acc += 1
                pytest.fail(f"Invalid case {name} unexpectedly accepted!")

    assert valid_bad == 0 and invalid_acc == 0
    assert valid_ok == 20 and invalid_rej >= 80
    assert statistics.median(lat_ms) < 5.0


def test_first_innings_target_setting_guard_and_second_innings_outcomes() -> None:
    # Build innings 1: 29 fours + 10 wickets or 20 overs totaling 178/4 (44 fours + 2 = 178).
    i1_178: list[DeliveryOutcome] = (
        [DeliveryOutcome.hit(4)] * 44
        + [DeliveryOutcome.hit(2)]
        + [_wkt(DismissalKind.BOWLED)] * 4
        + [DeliveryOutcome.hit(0)] * 71
    )
    st1, balls1 = _play_match(i1_178, [])
    assert st1.innings[0].runs == 178 and st1.innings[0].wickets == 4
    b1 = build_summary_facts(
        st1, balls1, summary_type="innings", innings_no=1, source_seq=len(balls1)
    )
    assert b1.target == 179
    lp1 = b1.llm_payload()
    assert lp1["inningsRole"] == "setting_target"
    assert lp1["isChasing"] is False
    assert lp1["targetSetForOpposition"] == 179
    assert "target" not in lp1 and "target" not in lp1["scores"]
    assert "winner" not in lp1 and "resultText" not in lp1

    t1 = b1.batting_team
    valid_hl = [{"factKey": f.fact_key, "text": f.text} for f in b1.facts[:3]]

    # Exact Match 125 innings-1 hallucination pattern MUST be rejected.
    bad_cases = [
        f"{t1} reached 178 for 4 in their full 20 overs, falling just one run short of the 179 target.",
        f"{t1} fell 1 run short of the target of 179.",
        f"{t1} needed 1 more run to win in 20 overs.",
        f"{t1} failed to chase 179.",
        f"{t1} won by 1 run.",
        f"{t1} defeated the opposition cleanly.",
        "Match tied after 20 overs.",
    ]
    for bad_sum in bad_cases:
        ok, _, reason = validate_summary_output(
            {"headline": f"{t1} 178/4 (20.0)", "summary": bad_sum, "highlights": valid_hl},
            b1,
            require_three_highlights=True,
        )
        assert ok is False, f"Accepted invalid innings-1 summary: {bad_sum}"
        assert reason == "first_innings_chase_hallucination"

    # Valid target-setting innings-1 summary (including deterministic output) MUST pass.
    det1_en = render_deterministic_summary(b1, language="en")
    assert (
        validate_summary_output(
            {
                "headline": det1_en["headline"],
                "summary": det1_en["summary"],
                "highlights": det1_en["highlights"],
            },
            b1,
            require_three_highlights=True,
        )[0]
        is True
    )
    assert (
        validate_summary_output(
            {
                "headline": f"{t1} posted 178/4 (20.0)",
                "summary": f"{t1} set a target of 179 runs after 20.0 overs.",
                "highlights": valid_hl,
            },
            b1,
            require_three_highlights=True,
        )[0]
        is True
    )

    # Second-innings tie, successful chase, failed chase (overs exhausted), and all-out checks.
    st_tie, b_tie = _play_match(
        [DeliveryOutcome.hit(1), *_all_out_10()],
        [DeliveryOutcome.hit(1), *_all_out_10()],
    )
    i2_tie = build_summary_facts(
        st_tie, b_tie, summary_type="innings", innings_no=2, source_seq=len(b_tie)
    )
    lp_tie = i2_tie.llm_payload()
    assert lp_tie["inningsRole"] == "chasing_target" and lp_tie["isChasing"] is True
    assert lp_tie["chaseTarget"] == 2
    assert (
        validate_summary_output(
            {
                "headline": f"{i2_tie.batting_team} won by 1 wicket",
                "summary": "Match finished.",
                "highlights": [{"factKey": f.fact_key, "text": f.text} for f in i2_tie.facts[:3]],
            },
            i2_tie,
            require_three_highlights=True,
        )[2]
        == "wrong_winner_tie"
    )

    st_win, b_win = _play_match([DeliveryOutcome.hit(1), *_all_out_10()], [DeliveryOutcome.hit(4)])
    i2_win = build_summary_facts(
        st_win, b_win, summary_type="innings", innings_no=2, source_seq=len(b_win)
    )
    assert (
        validate_summary_output(
            {
                "headline": "Failed chase",
                "summary": f"{i2_win.batting_team} fell short of 2.",
                "highlights": [{"factKey": f.fact_key, "text": f.text} for f in i2_win.facts[:3]],
            },
            i2_win,
            require_three_highlights=True,
        )[2]
        == "wrong_chase_outcome"
    )

    # All-out failed chase -> claiming "chased down" must fail.
    st_ao, b_ao = _play_match([DeliveryOutcome.hit(4), *_all_out_10()], _all_out_10())
    i2_ao = build_summary_facts(
        st_ao, b_ao, summary_type="innings", innings_no=2, source_seq=len(b_ao)
    )
    assert (
        validate_summary_output(
            {
                "headline": "All over",
                "summary": f"{i2_ao.batting_team} chased down 5.",
                "highlights": [{"factKey": f.fact_key, "text": f.text} for f in i2_ao.facts[:3]],
            },
            i2_ao,
            require_three_highlights=True,
        )[2]
        == "wrong_chase_outcome"
    )

    # Failed chase by overs exhausted (not all-out).
    st_ov, b_ov = _play_match(
        [DeliveryOutcome.hit(4)] * 10 + _all_out_10(),
        [DeliveryOutcome.hit(0)] * 120,
    )
    i2_ov = build_summary_facts(
        st_ov, b_ov, summary_type="innings", innings_no=2, source_seq=len(b_ov)
    )
    assert i2_ov.result_type == "win_by_runs"
    assert (
        validate_summary_output(
            {
                "headline": "Chased",
                "summary": f"{i2_ov.batting_team} chased down 41.",
                "highlights": [{"factKey": f.fact_key, "text": f.text} for f in i2_ov.facts[:3]],
            },
            i2_ov,
            require_three_highlights=True,
        )[2]
        == "wrong_chase_outcome"
    )


def test_hindi_and_hinglish_results_contain_no_english_result_leak() -> None:
    from krikbuzz.domain.intelligence import localize_result_text

    # 1. Completed win_by_wickets
    st_w, b_w = _play_match([DeliveryOutcome.hit(1), *_all_out_10()], [DeliveryOutcome.hit(4)])
    mb_w = build_summary_facts(st_w, b_w, summary_type="match", innings_no=0, source_seq=len(b_w))
    i2_w = build_summary_facts(st_w, b_w, summary_type="innings", innings_no=2, source_seq=len(b_w))
    for bundle in (mb_w, i2_w):
        hi = render_deterministic_summary(bundle, language="hi")
        hg = render_deterministic_summary(bundle, language="hinglish")
        assert "won by" not in hi["headline"].lower() and "विकेट" in hi["headline"]
        assert "won by" not in hg["headline"].lower() and "jeet" in hg["headline"].lower()
        assert "won by" not in " ".join(h["text"] for h in hi["highlights"]).lower()
        assert "won by" not in " ".join(h["text"] for h in hg["highlights"]).lower()
        assert "finished on" not in hi["summary"].lower()
        assert "finished on" not in hg["summary"].lower()
        assert "won by" not in (localize_result_text(bundle, "hi") or "").lower()
        assert "won by" not in (localize_result_text(bundle, "hinglish") or "").lower()
        assert len(hi["highlights"]) == 3 and len(hg["highlights"]) == 3

    # 2. Completed tie
    st_t, b_t = _play_match(
        [DeliveryOutcome.hit(1), *_all_out_10()], [DeliveryOutcome.hit(1), *_all_out_10()]
    )
    i2_t = build_summary_facts(st_t, b_t, summary_type="innings", innings_no=2, source_seq=len(b_t))
    hi_t = render_deterministic_summary(i2_t, language="hi")
    hg_t = render_deterministic_summary(i2_t, language="hinglish")
    assert "Match tied" not in hi_t["headline"] and "टाई" in hi_t["headline"]
    assert "tie raha" in hg_t["headline"].lower()
