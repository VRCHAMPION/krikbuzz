"""Pure commentary grounding payload construction and deterministic post-generation validators."""

from krikbuzz.domain.commentary.fallback import (
    build_deterministic_commentary,
    is_priority_delivery,
    priority_reasons,
    select_template_index,
)
from krikbuzz.domain.commentary.grounding import (
    MAX_COMMENTARY_LENGTH,
    build_commentary_input,
    build_compact_commentary_input,
    validate_batch_response,
    validate_commentary,
)
from krikbuzz.domain.commentary.templates import TEMPLATE_CATEGORIES

__all__ = [
    "MAX_COMMENTARY_LENGTH",
    "TEMPLATE_CATEGORIES",
    "build_commentary_input",
    "build_compact_commentary_input",
    "build_deterministic_commentary",
    "is_priority_delivery",
    "priority_reasons",
    "select_template_index",
    "validate_batch_response",
    "validate_commentary",
]
