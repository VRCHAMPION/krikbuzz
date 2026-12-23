"""Conservative deterministic blocklist pre-check for obvious abuse.

IMPORTANT (MOD-001.6): This module may ONLY reject clearly abusive text. It can never
approve a message; every message that passes here MUST still be moderated by the LLM.
"""

import re
import unicodedata
from dataclasses import dataclass

_LEET_MAP = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "@": "a",
        "$": "s",
        "!": "i",
    }
)
_REPEAT_RE = re.compile(r"(.)\1{2,}")
_NON_WORD_RE = re.compile(r"[\s._\-*/\\|]+")
# Strip only Latin combining marks (U+0300..U+036F) so Devanagari vowel matras stay intact.
_LATIN_COMBINING_RE = re.compile(r"[\u0300-\u036f]")


@dataclass(frozen=True, slots=True)
class BlocklistHit:
    category: str
    term: str


# High-precision phrases/tokens across English, romanised Hindi, and Devanagari.
# Ordinary cricket banter and criticism of play are deliberately excluded.
_EXACT_TOKENS: tuple[tuple[str, str], ...] = (
    ("fuck", "harassment"),
    ("fucker", "harassment"),
    ("motherfucker", "harassment"),
    ("bitch", "harassment"),
    ("asshole", "harassment"),
    ("cunt", "harassment"),
    ("slut", "sexual"),
    ("whore", "sexual"),
    ("rape", "sexual"),
    ("rapist", "sexual"),
    ("madarchod", "harassment"),
    ("behenchod", "harassment"),
    ("bhenchod", "harassment"),
    ("bhosdike", "harassment"),
    ("bhosdi", "harassment"),
    ("chutiya", "harassment"),
    ("chutiye", "harassment"),
    ("haramzada", "harassment"),
    ("randi", "sexual"),
    ("gandu", "harassment"),
    ("lodu", "harassment"),
    ("kutta", "harassment"),
    ("harami", "harassment"),
    ("nigger", "hate"),
    ("nigga", "hate"),
    ("faggot", "hate"),
    ("kys", "self_harm"),
    ("मादरचोद", "harassment"),
    ("बहनचोद", "harassment"),
    ("भोसड़ीके", "harassment"),
    ("भोसडीके", "harassment"),
    ("चूतिया", "harassment"),
    ("रंडी", "sexual"),
    ("हरामी", "harassment"),
    ("गांडू", "harassment"),
)

_PHRASES: tuple[tuple[str, str], ...] = (
    ("kill yourself", "self_harm"),
    ("go die", "self_harm"),
    ("i will kill you", "threat"),
    ("i ll kill you", "threat"),
    ("shoot you", "threat"),
    ("burn you alive", "threat"),
    ("ja mar ja", "self_harm"),
    ("tujhe maar dunga", "threat"),
    ("maar dunga", "threat"),
    ("जान से मार", "threat"),
    ("खुद को मार", "self_harm"),
)


def fold_for_match(text: str) -> str:
    """Casefold, strip Latin diacritics, map common leetspeak, and squeeze elongated letters."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    no_latin_marks = _LATIN_COMBINING_RE.sub("", decomposed)
    nfc = unicodedata.normalize("NFC", no_latin_marks)
    leet = nfc.translate(_LEET_MAP)
    squeezed = _REPEAT_RE.sub(r"\1", leet)
    return _NON_WORD_RE.sub(" ", squeezed).strip()


def match_blocklist(text: str) -> BlocklistHit | None:
    """Return a high-confidence rejection hit, or None to proceed to LLM moderation."""
    folded = fold_for_match(text)
    if not folded:
        return None
    for phrase, category in _PHRASES:
        if phrase in folded:
            return BlocklistHit(category=category, term=phrase)
    tokens = set(folded.split())
    for term, category in _EXACT_TOKENS:
        if term in tokens:
            return BlocklistHit(category=category, term=term)
    return None
