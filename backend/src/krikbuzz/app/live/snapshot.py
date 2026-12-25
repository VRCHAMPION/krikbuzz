"""The match snapshot (design 7.5), built from one committed (stream, cycle) row pair."""

from datetime import datetime
from typing import Any

from krikbuzz.app.live.codec import recent_of
from krikbuzz.app.live.payload import iso, result_payload, team_ref
from krikbuzz.domain.cricket.models import Team
from krikbuzz.domain.cricket.state import InningsState, MatchState, MatchStatus
from krikbuzz.domain.cricket.stats import (
    batting_card,
    bowling_card,
    current_partnership,
    dismissal_text,
    overs_display,
    player_name,
    team_stats,
)
from krikbuzz.domain.predictions import prediction_window


def _line(state: MatchState, inn: InningsState, player_id: str | None) -> dict[str, Any] | None:
    if player_id is None:
        return None
    line = inn.batter_line(player_id)
    return {
        "id": player_id,
        "name": player_name(state, player_id),
        "runs": line.runs,
        "balls": line.balls,
        "fours": line.fours,
        "sixes": line.sixes,
    }


def _over_by_over(inn: InningsState) -> list[dict[str, Any]]:
    rows = [
        {
            "over": o.over_no,
            "runs": o.runs,
            "wickets": o.wickets,
            "legalBalls": o.legal_balls,
            "complete": o.complete,
        }
        for o in inn.overs
    ]
    if inn.ended is None and inn.over_attempts > 0:
        rows.append(
            {
                "over": inn.over_no,
                "runs": inn.over_runs,
                "wickets": inn.over_wickets,
                "legalBalls": inn.over_legal,
                "complete": False,
            }
        )
    return rows


def _innings_card(state: MatchState, inn: InningsState) -> dict[str, Any]:
    stats = team_stats(inn)
    team = state.setup.team(inn.batting_team_id)
    return {
        "number": inn.number,
        "battingTeam": team_ref(team),
        "bowlingTeam": team_ref(state.setup.team(inn.bowling_team_id)),
        "runs": inn.runs,
        "wickets": inn.wickets,
        "overs": stats.overs,
        "legalBalls": inn.legal_balls,
        "runRate": stats.run_rate,
        "target": inn.target,
        "ended": inn.ended.value if inn.ended else None,
        "batting": [
            {
                "id": r.player_id,
                "name": r.name,
                "status": r.status.value,
                "dismissal": r.dismissal,
                "runs": r.runs,
                "balls": r.balls,
                "fours": r.fours,
                "sixes": r.sixes,
                "strikeRate": r.strike_rate,
            }
            for r in batting_card(state, inn)
            if r.status.value != "yet_to_bat"
        ],
        "yetToBat": [
            {"id": r.player_id, "name": r.name}
            for r in batting_card(state, inn)
            if r.status.value == "yet_to_bat"
        ],
        "extras": {
            "wides": inn.extras.wides,
            "noBalls": inn.extras.no_balls,
            "byes": inn.extras.byes,
            "legByes": inn.extras.leg_byes,
            "total": inn.extras.total,
        },
        "fallOfWickets": [
            {
                "wicket": f.wicket_no,
                "runs": f.team_runs,
                "overs": overs_display(f.legal_balls),
                "batter": player_name(state, f.batter_id),
            }
            for f in inn.fall_of_wickets
        ],
        "bowling": [
            {
                "id": r.player_id,
                "name": r.name,
                "overs": r.overs,
                "maidens": r.maidens,
                "runs": r.runs,
                "wickets": r.wickets,
                "economy": r.economy,
            }
            for r in bowling_card(state, inn)
        ],
        "overByOver": _over_by_over(inn),
    }


def build_snapshot(
    *,
    public_id: str,
    simulated: bool,
    cycle_no: int,
    cycle_status: str,
    cycle_first_seq: int,
    started_at: datetime,
    latest_seq: int,
    last_ball_at: datetime | None,
    state: MatchState,
    previous: dict[str, Any] | None,
    gate_innings: int = 1,
    gate_next_over: int = 1,
    commentary_map: dict[int, tuple[str, str | None, int]] | None = None,
) -> dict[str, Any]:
    setup = state.setup
    inn = state.current_innings
    stats = team_stats(inn)
    teams: tuple[Team, Team] = (setup.team_a, setup.team_b)
    partnership = current_partnership(inn)
    live_over = [d.label for d in inn.deliveries if d.over_no == inn.over_no][-12:]
    bowler = inn.bowler_line(inn.current_bowler_id) if inn.current_bowler_id else None
    first = state.innings[0]
    recent = recent_of(state)
    cmap = commentary_map or {}
    recent_items = []
    for i, d in enumerate(recent):
        seq = latest_seq - (len(recent) - 1 - i)
        cinfo = cmap.get(seq)
        d_inn = state.innings[d.innings - 1]
        wkt_text = (
            dismissal_text(state, d_inn, d.dismissed_id) if d.dismissed_id is not None else None
        )
        recent_items.append(
            {
                "seq": seq,
                "label": d.label,
                "innings": d.innings,
                "over": d.over_no,
                "legalBallsInOver": d.legal_in_over,
                "isLegal": d.is_legal,
                "batterName": player_name(state, d.striker_id),
                "bowlerName": player_name(state, d.bowler_id),
                "scoreAfterText": f"{d.runs_after}/{d.wickets_after}",
                "wicketText": wkt_text,
                "runsOffBat": d.outcome.bat_runs,
                "extraType": d.outcome.extra.value,
                "totalRuns": d.total_runs,
                "boundary": d.outcome.boundary,
                "wicket": d.dismissed_id is not None,
                "commentary": cinfo[1] if cinfo is not None else None,
                "commentaryStatus": cinfo[0] if cinfo is not None else "pending",
            }
        )
    return {
        "matchId": public_id,
        "simulated": simulated,
        "status": "completed" if state.status is MatchStatus.COMPLETED else "live",
        "cycle": {
            "no": cycle_no,
            "status": cycle_status,
            "teams": [team_ref(t) for t in teams],
            "toss": {"winnerId": setup.toss_winner_id, "decision": setup.toss_decision.value},
            "battingFirstId": setup.batting_first.id,
            "startedAt": iso(started_at),
        },
        "cycleStartSeq": cycle_first_seq,
        "latestSeq": latest_seq,
        "lastBallAt": iso(last_ball_at) if last_ball_at else None,
        "scoreboard": {
            "innings": inn.number,
            "battingTeam": team_ref(setup.team(inn.batting_team_id)),
            "bowlingTeam": team_ref(setup.team(inn.bowling_team_id)),
            "runs": stats.runs,
            "wickets": stats.wickets,
            "overs": stats.overs,
            "legalBalls": stats.legal_balls,
            "ballsRemaining": stats.balls_remaining,
            "runRate": stats.run_rate,
            "target": stats.target,
            "runsRequired": stats.runs_required,
            "requiredRunRate": stats.required_run_rate,
            "striker": _line(state, inn, inn.striker_id),
            "nonStriker": _line(state, inn, inn.non_striker_id),
            "bowler": (
                {
                    "id": bowler.player_id,
                    "name": player_name(state, bowler.player_id),
                    "overs": overs_display(bowler.legal_balls),
                    "runs": bowler.runs,
                    "wickets": bowler.wickets,
                }
                if bowler
                else None
            ),
            "currentOver": {"number": inn.over_no, "balls": live_over},
            "partnership": (
                {
                    "runs": partnership.runs,
                    "balls": partnership.balls,
                    "batters": [
                        {"id": pid, "name": player_name(state, pid)}
                        for pid in partnership.batter_ids
                    ],
                }
                if partnership
                else None
            ),
            "previousInnings": (
                {
                    "runs": first.runs,
                    "wickets": first.wickets,
                    "overs": overs_display(first.legal_balls),
                    "team": team_ref(setup.team(first.batting_team_id)),
                }
                if inn.number == 2
                else None
            ),
        },
        "scorecard": {"innings": [_innings_card(state, i) for i in state.innings]},
        "recent": recent_items,
        "predictionWindow": prediction_window(gate_innings, gate_next_over),
        "result": result_payload(state),
        "previousResult": previous,
    }
