"""Grounded Ask the Match domain: intents, entity resolution, fact engine, and validators."""

from krikbuzz.domain.ask.entities import (
    AmbiguousEntity,
    ResolvedEntity,
    resolve_player,
    resolve_team,
)
from krikbuzz.domain.ask.facts import AskAnswer, BallFactRow, MatchSnapshot, compute_answer
from krikbuzz.domain.ask.intents import (
    EXAMPLE_QUESTIONS,
    INTENT_SCHEMA,
    SUPPORTED_INTENTS,
    AskIntent,
    ParsedIntent,
    validate_parsed_intent,
)
from krikbuzz.domain.ask.parser import parse_question_fallback
from krikbuzz.domain.ask.validator import validate_phrased_answer

__all__ = [
    "EXAMPLE_QUESTIONS",
    "INTENT_SCHEMA",
    "SUPPORTED_INTENTS",
    "AmbiguousEntity",
    "AskAnswer",
    "AskIntent",
    "BallFactRow",
    "MatchSnapshot",
    "ParsedIntent",
    "ResolvedEntity",
    "compute_answer",
    "parse_question_fallback",
    "resolve_player",
    "resolve_team",
    "validate_parsed_intent",
    "validate_phrased_answer",
]
