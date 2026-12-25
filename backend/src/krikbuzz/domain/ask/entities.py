"""Entity resolution strictly scoped to participants in the current match cycle."""

import re
import unicodedata
from dataclasses import dataclass

from krikbuzz.domain.cricket.state import MatchState

_NON_ALNUM = re.compile(r"[^a-z0-9\s]+")
_SPACES = re.compile(r"\s+")

_STRIKER_ALIASES = frozenset({"striker", "current striker", "on strike", "batter on strike"})
_NON_STRIKER_ALIASES = frozenset({"non striker", "nonstriker", "other batter"})
_BOWLER_ALIASES = frozenset({"bowler", "current bowler"})


def normalize_text(value: str) -> str:
    stripped = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    cleaned = _NON_ALNUM.sub(" ", stripped.casefold())
    return _SPACES.sub(" ", cleaned).strip()


@dataclass(frozen=True, slots=True)
class ResolvedEntity:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class AmbiguousEntity:
    query: str
    candidates: tuple[str, ...]


def resolve_player(query: str | None, state: MatchState) -> ResolvedEntity | AmbiguousEntity | None:
    """Resolve a player strictly within this match's two squads. Never guesses on ties."""
    if not query:
        return None
    norm = normalize_text(query)
    if not norm:
        return None

    inn = state.current_innings
    if norm in _STRIKER_ALIASES and inn.striker_id:
        return ResolvedEntity(inn.striker_id, state.setup.player(inn.striker_id).name)
    if norm in _NON_STRIKER_ALIASES and inn.non_striker_id:
        return ResolvedEntity(inn.non_striker_id, state.setup.player(inn.non_striker_id).name)
    if norm in _BOWLER_ALIASES and inn.current_bowler_id:
        return ResolvedEntity(inn.current_bowler_id, state.setup.player(inn.current_bowler_id).name)

    players = [*state.setup.team_a.players, *state.setup.team_b.players]

    # 1. Exact full name or exact player ID
    exact = [p for p in players if normalize_text(p.name) == norm or p.id.casefold() == norm]
    if len(exact) == 1:
        return ResolvedEntity(exact[0].id, exact[0].name)

    # 2. Exact first or last name token match
    token_exact = [p for p in players if norm in normalize_text(p.name).split()]
    if len(token_exact) == 1:
        return ResolvedEntity(token_exact[0].id, token_exact[0].name)
    if len(token_exact) > 1:
        return AmbiguousEntity(query.strip(), tuple(p.name for p in token_exact))

    # 3. Substring / prefix match for minor typos/partial names (min 3 chars)
    if len(norm) >= 3:
        prefix = [
            p
            for p in players
            if any(tok.startswith(norm) for tok in normalize_text(p.name).split())
            or norm in normalize_text(p.name)
        ]
        if len(prefix) == 1:
            return ResolvedEntity(prefix[0].id, prefix[0].name)
        if len(prefix) > 1:
            return AmbiguousEntity(query.strip(), tuple(p.name for p in prefix))

    return None


def resolve_team(query: str | None, state: MatchState) -> ResolvedEntity | AmbiguousEntity | None:
    """Resolve a team strictly among the two teams playing this match."""
    if not query:
        return None
    norm = normalize_text(query)
    if not norm:
        return None

    teams = (state.setup.team_a, state.setup.team_b)
    if norm in ("batting", "batting team", "chasing", "chasing team"):
        t = state.setup.team(state.current_innings.batting_team_id)
        return ResolvedEntity(t.id, t.name)
    if norm in ("bowling", "bowling team", "fielding", "fielding team"):
        t = state.setup.team(state.current_innings.bowling_team_id)
        return ResolvedEntity(t.id, t.name)

    exact = [
        t
        for t in teams
        if normalize_text(t.name) == norm or t.code.casefold() == norm or t.id.casefold() == norm
    ]
    if len(exact) == 1:
        return ResolvedEntity(exact[0].id, exact[0].name)

    token = [t for t in teams if norm in normalize_text(t.name).split()]
    if len(token) == 1:
        return ResolvedEntity(token[0].id, token[0].name)
    if len(token) > 1:
        return AmbiguousEntity(query.strip(), tuple(t.name for t in token))

    if len(norm) >= 3:
        partial = [t for t in teams if norm in normalize_text(t.name)]
        if len(partial) == 1:
            return ResolvedEntity(partial[0].id, partial[0].name)
        if len(partial) > 1:
            return AmbiguousEntity(query.strip(), tuple(t.name for t in partial))

    return None
