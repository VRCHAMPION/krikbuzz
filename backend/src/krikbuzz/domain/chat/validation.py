"""Unicode NFC normalization and validation rules for fan chat messages."""

import unicodedata

MAX_CHAT_LENGTH = 280

# Bidirectional override and isolate characters that can spoof text rendering direction.
_BIDI_FORBIDDEN = frozenset(
    {
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


class ChatValidationError(ValueError):
    """Domain validation error carrying the contract error code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def normalize_and_validate(raw: object) -> str:
    """Normalize to Unicode NFC, trim outer whitespace, and validate length/control characters.

    Preserves legitimate scripts (Devanagari, romanised Hindi), punctuation, HTML-like plain
    text (rendered safely as text), and emoji joiners/variation selectors (U+200D, U+FE0F).
    """
    if not isinstance(raw, str):
        raise ChatValidationError("INVALID_MESSAGE", "Message text must be a string")

    normalized = unicodedata.normalize("NFC", raw).strip()
    if not normalized:
        raise ChatValidationError("EMPTY_MESSAGE", "Message cannot be empty")
    if len(normalized) > MAX_CHAT_LENGTH:
        raise ChatValidationError(
            "MESSAGE_TOO_LONG", f"Message must be at most {MAX_CHAT_LENGTH} characters"
        )

    for ch in normalized:
        if unicodedata.category(ch) == "Cc" or ch in _BIDI_FORBIDDEN:
            raise ChatValidationError(
                "INVALID_MESSAGE", "Message contains disallowed control characters"
            )
    return normalized
