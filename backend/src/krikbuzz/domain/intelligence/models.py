"""Immutable typed models for deterministic match intelligence, highlights, and summaries."""

from dataclasses import dataclass, field
from typing import Any, Literal

Language = Literal["en", "hi", "hinglish"]
SummaryType = Literal["innings", "match"]
HighlightKind = Literal["wicket", "boundary", "milestone", "partnership", "over", "result"]
Importance = Literal["high", "medium", "low"]

SUPPORTED_LANGUAGES: tuple[Language, ...] = ("en", "hi", "hinglish")


@dataclass(frozen=True, slots=True)
class HighlightEvent:
    id: str
    cycle: int
    innings: int
    seq: int
    label: str
    kind: HighlightKind
    importance: Importance
    score: int  # ranking score for G2 top-3 selection
    title: str
    description: str
    score_text: str
    player_id: str | None = None
    player_name: str | None = None
    team_id: str | None = None
    evidence_seqs: tuple[int, ...] = ()
    secondary_tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "cycle": self.cycle,
            "innings": self.innings,
            "seq": self.seq,
            "label": self.label,
            "kind": self.kind,
            "importance": self.importance,
            "rankScore": self.score,
            "title": self.title,
            "description": self.description,
            "scoreText": self.score_text,
            "playerId": self.player_id,
            "playerName": self.player_name,
            "teamId": self.team_id,
            "evidenceSeqs": list(self.evidence_seqs),
            "secondaryTags": list(self.secondary_tags),
        }


@dataclass(frozen=True, slots=True)
class TurningPoint:
    id: str
    cycle: int
    innings: int
    from_seq: int
    to_seq: int
    overs_label: str
    category: str
    title: str
    description: str
    reason: str
    metric_label: str
    importance_score: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "cycle": self.cycle,
            "innings": self.innings,
            "fromSeq": self.from_seq,
            "toSeq": self.to_seq,
            "oversLabel": self.overs_label,
            "category": self.category,
            "classification": "analytical_observation",
            "title": self.title,
            "description": self.description,
            "reason": self.reason,
            "metricLabel": self.metric_label,
        }


@dataclass(frozen=True, slots=True)
class PartnershipFacts:
    wicket_no: int
    innings: int
    team_id: str
    batter_a_id: str
    batter_a_name: str
    batter_a_runs: int
    batter_b_id: str
    batter_b_name: str
    batter_b_runs: int
    extras: int
    total_runs: int
    legal_balls: int
    run_rate: float | None
    start_score: str
    end_score: str
    start_seq: int
    end_seq: int
    active: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "wicketNo": self.wicket_no,
            "innings": self.innings,
            "teamId": self.team_id,
            "batters": [
                {"id": self.batter_a_id, "name": self.batter_a_name, "runs": self.batter_a_runs},
                {"id": self.batter_b_id, "name": self.batter_b_name, "runs": self.batter_b_runs},
            ],
            "extras": self.extras,
            "runs": self.total_runs,
            "legalBalls": self.legal_balls,
            "runRate": self.run_rate,
            "startScore": self.start_score,
            "endScore": self.end_score,
            "startSeq": self.start_seq,
            "endSeq": self.end_seq,
            "active": self.active,
        }


@dataclass(frozen=True, slots=True)
class PhaseBreakdown:
    name: str
    start_over: int
    end_over: int
    status: Literal["completed", "active", "future"]
    runs: int
    wickets: int
    legal_balls: int
    overs: str
    run_rate: float | None
    boundaries: int
    dot_balls: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "overRange": f"{self.start_over}-{self.end_over}",
            "status": self.status,
            "runs": self.runs,
            "wickets": self.wickets,
            "legalBalls": self.legal_balls,
            "overs": self.overs,
            "runRate": self.run_rate,
            "boundaries": self.boundaries,
            "dotBalls": self.dot_balls,
        }


@dataclass(frozen=True, slots=True)
class ChaseIntelligence:
    status: Literal["not_started", "in_progress", "won", "tied", "all_out", "overs_exhausted"]
    batting_team: str
    target: int
    runs: int
    wickets: int
    runs_remaining: int
    legal_balls_remaining: int
    wickets_remaining: int
    overs: str
    current_run_rate: float | None
    required_run_rate: float | None
    runs_per_ball: float | None
    last_two_overs_runs: int | None
    last_two_overs_rate: float | None
    rate_delta: float | None
    crr_projected_score: int | None
    observation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "battingTeam": self.batting_team,
            "target": self.target,
            "runs": self.runs,
            "wickets": self.wickets,
            "runsRemaining": self.runs_remaining,
            "ballsRemaining": self.legal_balls_remaining,
            "wicketsRemaining": self.wickets_remaining,
            "overs": self.overs,
            "currentRunRate": self.current_run_rate,
            "requiredRunRate": self.required_run_rate,
            "runsPerBall": self.runs_per_ball,
            "lastTwoOversRuns": self.last_two_overs_runs,
            "lastTwoOversRate": self.last_two_overs_rate,
            "rateDelta": self.rate_delta,
            "crrProjectedScore": self.crr_projected_score,
            "projectedNote": (
                "Projected total assumes the current run rate continues; not a prediction."
                if self.crr_projected_score is not None
                else None
            ),
            "observation": self.observation,
        }


@dataclass(frozen=True, slots=True)
class SummaryFact:
    fact_key: str
    category: str
    text: str
    numeric_values: tuple[str, ...]
    entity_names: tuple[str, ...]
    evidence_seqs: tuple[int, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "factKey": self.fact_key,
            "category": self.category,
            "text": self.text,
            "numericValues": list(self.numeric_values),
            "entityNames": list(self.entity_names),
            "evidenceSeqs": list(self.evidence_seqs),
        }


@dataclass(frozen=True, slots=True)
class SummaryFactsBundle:
    """Authoritative structured bundle passed to both deterministic renderer and LLM validator."""

    cycle: int
    summary_type: SummaryType
    innings: int  # 0 for match, 1 or 2 for innings
    source_seq: int
    completed: bool
    team_names: tuple[str, ...]
    player_names: tuple[str, ...]
    batting_team: str
    bowling_team: str
    scores: dict[str, Any]
    winner: str | None
    result_type: str | None
    margin: int | None
    balls_remaining: int | None
    target: int | None
    result_text: str | None
    top_batter: dict[str, Any] | None
    top_bowler: dict[str, Any] | None
    best_partnership: dict[str, Any] | None
    most_productive_over: dict[str, Any] | None
    most_economical_bowler: dict[str, Any] | None
    facts: tuple[SummaryFact, ...]
    highlights: tuple[HighlightEvent, ...]
    turning_points: tuple[TurningPoint, ...]
    allowed_numbers: frozenset[str] = field(default_factory=frozenset)
    allowed_milestones: frozenset[str] = field(default_factory=frozenset)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle": self.cycle,
            "summaryType": self.summary_type,
            "innings": self.innings,
            "sourceSeq": self.source_seq,
            "completed": self.completed,
            "teamNames": list(self.team_names),
            "playerNames": list(self.player_names),
            "battingTeam": self.batting_team,
            "bowlingTeam": self.bowling_team,
            "scores": self.scores,
            "winner": self.winner,
            "resultType": self.result_type,
            "margin": self.margin,
            "ballsRemaining": self.balls_remaining,
            "target": self.target,
            "resultText": self.result_text,
            "topBatter": self.top_batter,
            "topBowler": self.top_bowler,
            "bestPartnership": self.best_partnership,
            "mostProductiveOver": self.most_productive_over,
            "mostEconomicalBowler": self.most_economical_bowler,
            "facts": [f.to_dict() for f in self.facts],
            "allowedNumbers": sorted(self.allowed_numbers),
            "allowedMilestones": sorted(self.allowed_milestones),
        }

    def llm_payload(self) -> dict[str, Any]:
        """Compact facts sent to an LLM (never sends raw ball streams or user data)."""
        base: dict[str, Any] = {
            "cycle": self.cycle,
            "summaryType": self.summary_type,
            "innings": self.innings,
            "completed": self.completed,
            "teams": list(self.team_names),
            "battingTeam": self.batting_team,
            "bowlingTeam": self.bowling_team,
            "facts": [
                {"factKey": f.fact_key, "category": f.category, "text": f.text}
                for f in self.facts[:8]
            ],
        }
        if self.summary_type == "innings" and self.innings == 1:
            scores_i1 = {k: v for k, v in self.scores.items() if k != "target"}
            base.update(
                {
                    "inningsRole": "setting_target",
                    "isChasing": False,
                    "scores": scores_i1,
                    "targetSetForOpposition": self.target,
                }
            )
            return base
        if self.summary_type == "innings" and self.innings == 2:
            scores_i2 = {k: v for k, v in self.scores.items() if k != "target"}
            base.update(
                {
                    "inningsRole": "chasing_target",
                    "isChasing": True,
                    "scores": scores_i2,
                    "chaseTarget": self.target,
                    "winner": self.winner,
                    "margin": self.margin,
                    "ballsRemaining": self.balls_remaining,
                    "resultText": self.result_text,
                }
            )
            return base
        base.update(
            {
                "inningsRole": "completed_match" if self.completed else "match_in_progress",
                "scores": self.scores,
                "winner": self.winner,
                "margin": self.margin,
                "ballsRemaining": self.balls_remaining,
                "target": self.target,
                "resultText": self.result_text,
            }
        )
        return base
