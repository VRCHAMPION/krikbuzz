"""Strict grounding validator for optional LLM-phrased Ask the Match answers.

Checks:
1. Non-empty, single concise message, no markup.
2. All `usedFactIds` exist in the computed fact set.
3. Every numeric value (integer/decimal/number word) appears in the allowed fact values
   (or a flagged incorrect premise when explicitly described as the user's claim).
4. Every player/team name from the match roster mentioned in the answer appears in the facts.
5. Basic entity-number attribution guard: if two distinct players have different numeric values
   in the facts, reject a sentence claiming Player A has Player B's number.
"""

import re
from typing import Any

from krikbuzz.domain.cricket.state import MatchState

_DIGIT_RE = re.compile(r"\d+(?:\.\d+)?")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_MARKUP_RE = re.compile(r"[<>*#`]")

_WORD_TO_NUM = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}


def _extract_numbers(text: str) -> set[str]:
    out: set[str] = set()
    for raw in _DIGIT_RE.findall(text):
        out.add(raw)
        try:
            f = float(raw)
            out.add(f"{f:.2f}")
            out.add(f"{f:.1f}")
            if f.is_integer():
                out.add(str(int(f)))
        except ValueError:
            pass
    return out


def validate_phrased_answer(
    *,
    answer: str,
    used_fact_ids: list[str],
    facts: list[dict[str, Any]],
    state: MatchState,
    premise_check: dict[str, Any] | None = None,
) -> tuple[bool, str | None]:
    """Return `(True, None)` only if the phrased answer is strictly grounded in `facts`."""
    cleaned = answer.strip()
    if not cleaned:
        return False, "empty"
    if len(cleaned) > 600:
        return False, "too_long"
    if _MARKUP_RE.search(cleaned):
        return False, "markup"

    fact_ids = {str(f["id"]) for f in facts}
    if not used_fact_ids or any(fid not in fact_ids for fid in used_fact_ids):
        return False, "invalid_fact_id"

    allowed_nums: set[str] = set()
    facts_blob = " ".join(f"{f.get('label', '')} {f.get('value', '')}" for f in facts).lower()
    for f in facts:
        allowed_nums.update(_extract_numbers(f"{f.get('label', '')} {f.get('value', '')}"))
    if premise_check and premise_check.get("claimed") is not None:
        allowed_nums.update(_extract_numbers(str(premise_check["claimed"])))

    for raw in _DIGIT_RE.findall(cleaned):
        forms = _extract_numbers(raw)
        if not (forms & allowed_nums):
            return False, "ungrounded_number"

    for w in _WORD_RE.findall(cleaned.lower()):
        if w in _WORD_TO_NUM:
            val_str = str(_WORD_TO_NUM[w])
            if val_str not in allowed_nums:
                return False, "ungrounded_number_word"

    low = cleaned.lower()
    # Every match participant named in the answer must be supported by the facts blob.
    for player in (*state.setup.team_a.players, *state.setup.team_b.players):
        last = player.name.split()[-1].lower()
        if (
            (
                player.name.lower() in low
                or (len(last) >= 4 and re.search(rf"\b{re.escape(last)}\b", low))
            )
            and last not in facts_blob
            and player.name.lower() not in facts_blob
        ):
            return False, "ungrounded_player"

    # Cross-player attribution check: when two fact entries carry different single integers,
    # reject "<PlayerA> ... <PlayerB's number>" within the same short clause.
    player_vals: dict[str, set[str]] = {}
    for f in facts:
        lbl = str(f.get("label", ""))
        for player in (*state.setup.team_a.players, *state.setup.team_b.players):
            if (
                player.name.lower() == lbl.lower()
                or player.name.lower() in str(f.get("value", "")).lower()
            ):
                first_nums = _DIGIT_RE.findall(str(f.get("value", "")))
                if first_nums:
                    player_vals.setdefault(player.name.split()[-1].lower(), set()).add(
                        first_nums[0]
                    )
    if len(player_vals) >= 2:
        for clause in re.split(r"[.;,]| vs | while | whereas ", low):
            mentioned = [ln for ln in player_vals if re.search(rf"\b{re.escape(ln)}\b", clause)]
            if len(mentioned) == 1:
                owner = mentioned[0]
                nums_here = set(_DIGIT_RE.findall(clause))
                other_only = (
                    set().union(*(v for k, v in player_vals.items() if k != owner))
                    - player_vals[owner]
                )
                if nums_here & other_only:
                    return False, "wrong_attribution"

    return True, None
