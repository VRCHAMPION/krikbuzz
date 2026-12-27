"""Pure deterministic cricket match intelligence, highlights, turning points, and summaries."""

from krikbuzz.domain.intelligence.facts import (
    build_catch_up,
    build_player_insights,
    build_summary_facts,
    compute_chase_intelligence,
    compute_partnerships,
    compute_phases,
    detect_highlights,
    detect_turning_points,
)
from krikbuzz.domain.intelligence.models import (
    SUPPORTED_LANGUAGES,
    ChaseIntelligence,
    HighlightEvent,
    Language,
    PartnershipFacts,
    PhaseBreakdown,
    SummaryFact,
    SummaryFactsBundle,
    TurningPoint,
)
from krikbuzz.domain.intelligence.narratives import (
    localize_result_text,
    render_deterministic_summary,
    validate_summary_output,
)

__all__ = [
    "SUPPORTED_LANGUAGES",
    "ChaseIntelligence",
    "HighlightEvent",
    "Language",
    "PartnershipFacts",
    "PhaseBreakdown",
    "SummaryFact",
    "SummaryFactsBundle",
    "TurningPoint",
    "build_catch_up",
    "build_player_insights",
    "build_summary_facts",
    "compute_chase_intelligence",
    "compute_partnerships",
    "compute_phases",
    "detect_highlights",
    "detect_turning_points",
    "localize_result_text",
    "render_deterministic_summary",
    "validate_summary_output",
]
