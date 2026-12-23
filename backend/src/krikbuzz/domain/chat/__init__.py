"""Pure chat domain rules: normalization, validation, and pre-check blocklist."""

from krikbuzz.domain.chat.blocklist import BlocklistHit, fold_for_match, match_blocklist
from krikbuzz.domain.chat.validation import (
    MAX_CHAT_LENGTH,
    ChatValidationError,
    normalize_and_validate,
)

__all__ = [
    "MAX_CHAT_LENGTH",
    "BlocklistHit",
    "ChatValidationError",
    "fold_for_match",
    "match_blocklist",
    "normalize_and_validate",
]
