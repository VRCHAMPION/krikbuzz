"""Bowling rules: who may bowl the next over.

Rules: at most 4 overs per bowler, no two consecutive overs, and only players with a bowling
rating. A choice is also rejected when it would leave the innings with no legal way to
finish all 20 overs (the "greedy trap": a team whose best bowlers use up their quota early).
"""

from functools import cache

from krikbuzz.domain.cricket.state import (
    LEGAL_BALLS_PER_OVER,
    MAX_BOWLER_OVERS,
    MAX_OVERS,
    InningsState,
    MatchState,
)


@cache
def schedule_is_feasible(quotas: tuple[int, ...], previous: int | None, overs_left: int) -> bool:
    """Can ``overs_left`` overs still be bowled? ``quotas`` are overs remaining per bowler and
    ``previous`` is the index of the bowler who bowled the last over (cannot bowl next)."""
    if overs_left == 0:
        return True
    if sum(quotas) < overs_left:
        return False
    for i, quota in enumerate(quotas):
        if quota > 0 and i != previous:
            remaining = (*quotas[:i], quota - 1, *quotas[i + 1 :])
            if schedule_is_feasible(remaining, i, overs_left - 1):
                return True
    return False


def overs_bowled(innings: InningsState, player_id: str) -> int:
    line = innings.bowler_line(player_id)
    return 0 if line is None else line.legal_balls // LEGAL_BALLS_PER_OVER


def overs_left_including_current(innings: InningsState) -> int:
    return MAX_OVERS - (innings.over_no - 1)


def bowler_problem(state: MatchState, player_id: str) -> str | None:
    """Why this player cannot bowl the next over, or None if they can."""
    inn = state.current_innings
    team = state.setup.team(inn.bowling_team_id)
    if not team.has_player(player_id):
        return "not a member of the bowling team"
    if not team.player(player_id).can_bowl:
        return "is not a bowler"
    if player_id == inn.last_over_bowler_id:
        return "bowled the previous over"
    if overs_bowled(inn, player_id) >= MAX_BOWLER_OVERS:
        return f"has already bowled {MAX_BOWLER_OVERS} overs"
    ids = team.bowler_ids
    quotas = tuple(MAX_BOWLER_OVERS - overs_bowled(inn, pid) for pid in ids)
    index = ids.index(player_id)
    after = (*quotas[:index], quotas[index] - 1, *quotas[index + 1 :])
    if not schedule_is_feasible(after, index, overs_left_including_current(inn) - 1):
        return "would leave no legal bowler to finish the innings"
    return None


def legal_bowler_choices(state: MatchState) -> tuple[str, ...]:
    """Every player who may bowl the next over, in batting order."""
    team = state.setup.team(state.current_innings.bowling_team_id)
    return tuple(pid for pid in team.bowler_ids if bowler_problem(state, pid) is None)
