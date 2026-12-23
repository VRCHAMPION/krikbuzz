"""Public delivery object (design 7.4) and WebSocket frame helpers.

The delivery object is built once, when the delivery is committed, from the real engine
result. It is stored verbatim (`balls.payload`), so history, replay and live frames are the
same bytes and no route ever recomputes a scoreboard.
"""

import json
from datetime import UTC, datetime
from typing import Any

from krikbuzz.domain.cricket.deliveries import Delivery
from krikbuzz.domain.cricket.models import Team
from krikbuzz.domain.cricket.state import MatchState, MatchStatus
from krikbuzz.domain.cricket.stats import dismissal_text, overs_display, result_text
from krikbuzz.domain.predictions import gate_from_innings, prediction_window

PROTOCOL_VERSION = 1


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def team_ref(team: Team) -> dict[str, str]:
    return {"id": team.id, "code": team.code, "name": team.name}


def _person(state: MatchState, player_id: str) -> dict[str, str]:
    return {"id": player_id, "name": state.setup.player(player_id).name}


def _result(state: MatchState) -> dict[str, Any] | None:
    result = state.result
    if state.status is not MatchStatus.COMPLETED or result is None:
        return None
    return {
        "type": result.type.value,
        "winnerId": result.winner_id,
        "margin": result.margin,
        "ballsRemaining": result.balls_remaining,
        "text": result_text(state),
    }


def result_payload(state: MatchState) -> dict[str, Any] | None:
    return _result(state)


def ball_payload(
    *,
    public_id: str,
    seq: int,
    cycle_no: int,
    delivery: Delivery,
    state: MatchState,
    timestamp: datetime,
) -> dict[str, Any]:
    """The delivery object for `delivery`, which produced `state`."""
    innings = state.innings[delivery.innings - 1]
    outcome = delivery.outcome
    wicket: dict[str, Any] | None = None
    if outcome.wicket is not None and delivery.dismissed_id is not None:
        w = outcome.wicket
        bowler_credited = w.credited_to_bowler
        wicket = {
            "kind": w.kind.value,
            "playerOut": _person(state, delivery.dismissed_id),
            "bowler": _person(state, delivery.bowler_id) if bowler_credited else None,
            "fielder": _person(state, w.fielder_id) if w.fielder_id else None,
            "text": dismissal_text(state, innings, delivery.dismissed_id),
        }

    def crease(player_id: str | None) -> dict[str, Any] | None:
        if player_id is None:
            return None
        line = innings.batter_line(player_id)
        return {
            **_person(state, player_id),
            "runs": line.runs,
            "balls": line.balls,
        }

    figures = innings.bowler_line(delivery.bowler_id)
    curr = state.current_innings
    gate_innings, gate_next_over = gate_from_innings(
        innings_no=curr.number,
        over_no=curr.over_no,
        over_attempts=curr.over_attempts,
        ended=curr.ended,
    )
    return {
        "matchId": public_id,
        "seq": seq,
        "cycle": cycle_no,
        "innings": delivery.innings,
        "over": delivery.over_no,
        "ballInOver": delivery.ball_in_over,
        "legalBallsInOver": delivery.legal_in_over,
        "label": delivery.label,
        "isLegal": delivery.is_legal,
        "battingTeam": team_ref(state.setup.team(delivery.batting_team_id)),
        "batter": _person(state, delivery.striker_id),
        "nonStriker": _person(state, delivery.non_striker_id),
        "bowler": _person(state, delivery.bowler_id),
        "runsOffBat": outcome.bat_runs,
        "extras": {"type": outcome.extra.value, "runs": outcome.extra_runs},
        "totalRuns": delivery.total_runs,
        "boundary": outcome.boundary,
        "isFreeHit": delivery.is_free_hit,
        "wicket": wicket,
        "scoreAfter": {
            "runs": delivery.runs_after,
            "wickets": delivery.wickets_after,
            "legalBalls": delivery.legal_in_innings,
            "overs": overs_display(delivery.legal_in_innings),
        },
        "crease": {
            "striker": crease(delivery.striker_after_id),
            "nonStriker": crease(delivery.non_striker_after_id),
        },
        "bowlerFigures": {
            "id": delivery.bowler_id,
            "legalBalls": figures.legal_balls if figures else 0,
            "runs": figures.runs if figures else 0,
            "wickets": figures.wickets if figures else 0,
        },
        "target": innings.target,
        "inningsEnd": delivery.innings_end.value if delivery.innings_end else None,
        "result": _result(state) if delivery.innings_end and delivery.innings == 2 else None,
        "predictionWindow": prediction_window(gate_innings, gate_next_over),
        "timestamp": iso(timestamp),
        "commentary": None,
        "commentaryStatus": "pending",
    }


def ball_frame(payload_text: str) -> str:
    """A `ball` frame from stored delivery JSON: the same fields plus `type` and `v`."""
    return '{"type":"ball","v":%d,%s' % (PROTOCOL_VERSION, payload_text.lstrip()[1:])  # noqa: UP031


def control_frame(frame_type: str, **fields: object) -> str:
    return compact({"type": frame_type, "v": PROTOCOL_VERSION, **fields})


def transition_frames(ball: dict[str, Any]) -> list[str]:
    """`match_transition` frames implied by a committed delivery (sent after its `ball` frame)."""
    frames: list[str] = []
    seq, cycle, innings = ball["seq"], ball["cycle"], ball["innings"]
    if ball.get("inningsEnd"):
        if ball.get("result") is None:
            frames.append(
                control_frame(
                    "match_transition",
                    event="innings_ended",
                    cycle=cycle,
                    innings=innings,
                    ballSeq=seq,
                    result=None,
                )
            )
        else:
            frames.append(
                control_frame(
                    "match_transition",
                    event="cycle_completed",
                    cycle=cycle,
                    innings=innings,
                    ballSeq=seq,
                    result=ball["result"],
                )
            )
            frames.append(
                control_frame(
                    "match_transition",
                    event="cycle_started",
                    cycle=cycle + 1,
                    innings=1,
                    ballSeq=None,
                    result=None,
                )
            )
    return frames
