"""Deterministic grounding input extraction and post-generation commentary validation.

Honest limitation: rule-based validation cannot catch every subtle semantic fabrication in
free-form prose. It acts as a conservative guardrail rejecting unsupported descriptions,
wrong entities, wrong numbers/number words, mismatched wickets/boundaries/extras, and
markup. Uncertain outputs are rejected safely for retry.
"""

import re
from typing import Any

from krikbuzz.domain.cricket.teams import all_teams

MAX_COMMENTARY_LENGTH = 160

_WORD_TO_NUM: dict[str, int] = {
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

# Unsupported physical details, shot types, field positions, speed, weather, crowd, emotions.
_FORBIDDEN_PHRASES: tuple[str, ...] = (
    "cover drive",
    "straight drive",
    "on drive",
    "off drive",
    "pull shot",
    "hook shot",
    "cut shot",
    "sweep shot",
    "reverse sweep",
    "upper cut",
    "scoop",
    "ramp shot",
    "slog sweep",
    "helicopter shot",
    "extra cover",
    "mid-off",
    "mid off",
    "mid-on",
    "mid on",
    "long-on",
    "long on",
    "long-off",
    "long off",
    "deep square",
    "square leg",
    "fine leg",
    "third man",
    "cow corner",
    "point boundary",
    "mid-wicket",
    "midwicket",
    "short leg",
    "silly point",
    "first slip",
    "second slip",
    "yorker",
    "bouncer",
    "full toss",
    "good length",
    "half volley",
    "googly",
    "doosra",
    "carrom",
    "arm ball",
    "off-cutter",
    "leg-cutter",
    "slower ball",
    "knuckle ball",
    "km/h",
    "kph",
    "mph",
    "swings away",
    "swings in",
    "in-swing",
    "out-swing",
    "seams",
    "turns sharply",
    "huge turn",
    "extra bounce",
    "low bounce",
    "deck",
    "crowd",
    "spectator",
    "fans erupt",
    "roars",
    "erupts",
    "stadium",
    "wankhede",
    "eden gardens",
    "chinnaswamy",
    "chepauk",
    "mcg",
    "lord's",
    "lords",
    "weather",
    "rain",
    "drizzle",
    "sunshine",
    "humidity",
    "wind",
    "breeze",
    "nervous",
    "angry",
    "furious",
    "ecstatic",
    "heartbreak",
    "devastated",
    "smiles",
    "grins",
    "celebrates wildly",
    "consecutive",
    "in a row",
    "hat-trick",
    "hat trick",
    "half-century",
    "half century",
    "century",
    "maiden",
    "five-for",
    "fifer",
    "record",
    "career best",
    "http://",
    "https://",
    "www.",
)

_FORBIDDEN_WORDS = frozenset(
    {
        "drive",
        "driven",
        "pulls",
        "pulled",
        "sweeps",
        "swept",
        "slips",
        "gully",
        "slip",
        "edged",
        "edges",
        "inside-edge",
        "outside-edge",
        "pitch",
        "crowd",
        "ton",
        "fifty",
        "hundred",
        "pressure",
    }
)

_SPEED_UNITS = frozenset({"km/h", "kph", "mph"})
_URL_PREFIXES = frozenset({"http://", "https://", "www."})
# Allow simple English inflections on single-word forbidden nouns/verbs while avoiding substring
# collisions ("mph"/"Mpho", "rain"/"strain", "wind"/"winding", "record"/"recorded").
_WORD_INFLECTIONS: dict[str, str] = {
    "yorker": r"yorkers?",
    "bouncer": r"bouncers?",
    "googly": r"(?:googly|googlies)",
    "doosra": r"doosras?",
    "scoop": r"scoops?",
    "crowd": r"crowds?",
    "spectator": r"spectators?",
    "roars": r"roars?",
    "erupts": r"erupts?",
    "stadium": r"stadiums?",
    "rain": r"rain(?:s|ing|ed|y)?",
    "wind": r"wind(?:s|y)?",
    "seams": r"seams?",
    "smiles": r"smiles?",
    "grins": r"grins?",
    "century": r"(?:century|centuries)",
    "maiden": r"maidens?",
    "fifer": r"fifers?",
    "record": r"records?",
}


def _compile_forbidden_patterns() -> tuple[re.Pattern[str], ...]:
    patterns: list[re.Pattern[str]] = []
    for phrase in _FORBIDDEN_PHRASES:
        if phrase in _URL_PREFIXES:
            patterns.append(re.compile(re.escape(phrase), re.IGNORECASE))
        elif phrase in _SPEED_UNITS:
            # Reject attached or separated numeric prefixes (e.g. "90mph", "90 mph", "150km/h")
            # while allowing letters on either side (e.g. "Mpho", "triumph").
            patterns.append(re.compile(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", re.IGNORECASE))
        elif phrase in _WORD_INFLECTIONS:
            patterns.append(
                re.compile(rf"(?<![a-z]){_WORD_INFLECTIONS[phrase]}(?![a-z])", re.IGNORECASE)
            )
        else:
            patterns.append(re.compile(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", re.IGNORECASE))
    return tuple(patterns)


_FORBIDDEN_PATTERNS = _compile_forbidden_patterns()

_WICKET_WORDS = re.compile(
    r"\b(out|bowled|caught|lbw|stumped|run[\s-]out|wicket|dismissed|departs)\b", re.IGNORECASE
)
_DIGIT_RE = re.compile(r"\d+")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_MARKUP_RE = re.compile(r"[<>*#`]")

# All known player last/full names from the static roster for cross-player hallucination checks.
_ALL_PLAYERS: dict[str, str] = {}
for _team in all_teams():
    for _player in _team.players:
        _ALL_PLAYERS[_player.id] = _player.name


def _last_name(full_name: str) -> str:
    parts = full_name.strip().split()
    return parts[-1] if parts else full_name


def build_commentary_input(ball_payload: dict[str, Any]) -> dict[str, Any]:
    """Extract only authoritative facts belonging to this single delivery."""
    wicket_raw = ball_payload.get("wicket")
    wicket: dict[str, Any] | None = None
    if isinstance(wicket_raw, dict):
        wicket = {
            "kind": wicket_raw.get("kind"),
            "playerOut": wicket_raw.get("playerOut", {}).get("name"),
            "bowler": (
                wicket_raw["bowler"]["name"] if isinstance(wicket_raw.get("bowler"), dict) else None
            ),
            "fielder": (
                wicket_raw["fielder"]["name"]
                if isinstance(wicket_raw.get("fielder"), dict)
                else None
            ),
        }

    extras = ball_payload.get("extras") or {}
    score = ball_payload.get("scoreAfter") or {}
    crease = ball_payload.get("crease") or {}
    striker_after = crease.get("striker")
    return {
        "matchId": str(ball_payload.get("matchId") or "demo"),
        "cycle": int(ball_payload.get("cycle", 1)),
        "seq": int(ball_payload["seq"]),
        "label": str(ball_payload["label"]),
        "innings": int(ball_payload["innings"]),
        "over": int(ball_payload.get("over", 1)),
        "battingTeam": str((ball_payload.get("battingTeam") or {}).get("name", "")),
        "batter": str((ball_payload.get("batter") or {}).get("name", "")),
        "nonStriker": str((ball_payload.get("nonStriker") or {}).get("name", "")),
        "bowler": str((ball_payload.get("bowler") or {}).get("name", "")),
        "runsOffBat": int(ball_payload.get("runsOffBat", 0)),
        "extraType": str(extras.get("type", "none")),
        "extraRuns": int(extras.get("runs", 0)),
        "totalRuns": int(ball_payload.get("totalRuns", 0)),
        "boundary": ball_payload.get("boundary"),
        "isLegal": bool(ball_payload.get("isLegal", True)),
        "isFreeHit": bool(ball_payload.get("isFreeHit", False)),
        "wicket": wicket,
        "scoreAfter": {
            "runs": int(score.get("runs", 0)),
            "wickets": int(score.get("wickets", 0)),
            "overs": str(score.get("overs", "0.0")),
        },
        "batterRunsAfter": (
            int(striker_after["runs"])
            if isinstance(striker_after, dict)
            and striker_after.get("name") == ball_payload.get("batter", {}).get("name")
            else None
        ),
        "target": ball_payload.get("target"),
        "inningsEnd": ball_payload.get("inningsEnd"),
        "result": (
            ball_payload["result"].get("text")
            if isinstance(ball_payload.get("result"), dict)
            else None
        ),
    }


def build_compact_commentary_input(facts: dict[str, Any]) -> dict[str, Any]:
    """Build a token-efficient delivery dict preserving unambiguous player roles.

    Uses explicit `bat` (striker) and `bowl` (bowler) keys so models never confuse `b` with
    cricket's `b <bowler>` notation, and omits null/default fields to save input tokens.
    """
    score = facts.get("scoreAfter") or {}
    item: dict[str, Any] = {
        "s": int(facts["seq"]),
        "ov": str(facts["label"]),
        "bat": _last_name(str(facts.get("batter") or "")),
        "bowl": _last_name(str(facts.get("bowler") or "")),
        "rb": int(facts.get("runsOffBat", 0)),
        "t": int(facts.get("totalRuns", 0)),
        "sc": f"{int(score.get('runs', 0))}/{int(score.get('wickets', 0))}",
    }
    extra_type = str(facts.get("extraType") or "none")
    if extra_type != "none":
        item["ex"] = f"{extra_type}:{int(facts.get('extraRuns', 0))}"
    boundary = facts.get("boundary")
    if boundary in (4, 6):
        item["bd"] = int(boundary)
    if facts.get("isFreeHit"):
        item["fh"] = 1
    wicket = facts.get("wicket")
    if isinstance(wicket, dict):
        item["w"] = str(wicket.get("kind") or "out")
        if wicket.get("playerOut"):
            item["wo"] = _last_name(str(wicket["playerOut"]))
    batter_after = facts.get("batterRunsAfter")
    runs_bat = int(facts.get("runsOffBat", 0))
    if isinstance(batter_after, int) and runs_bat > 0:
        before = batter_after - runs_bat
        if before < 100 <= batter_after or before < 50 <= batter_after:
            item["br"] = batter_after
    if facts.get("inningsEnd"):
        item["ie"] = str(facts["inningsEnd"])
    if facts.get("result"):
        item["res"] = str(facts["result"])
    return item


def _allowed_numbers(facts: dict[str, Any]) -> set[int]:
    score = facts["scoreAfter"]
    nums: set[int] = {
        int(facts["runsOffBat"]),
        int(facts["extraRuns"]),
        int(facts["totalRuns"]),
        int(facts["innings"]),
        int(facts["over"]),
        int(score["runs"]),
        int(score["wickets"]),
    }
    for raw_num in _DIGIT_RE.findall(str(facts["label"])):
        nums.add(int(raw_num))
    for part in str(score["overs"]).split("."):
        if part.isdigit():
            nums.add(int(part))
    if facts.get("boundary") is not None:
        nums.add(int(facts["boundary"]))
    if facts.get("target") is not None:
        nums.add(int(facts["target"]))
    if facts.get("batterRunsAfter") is not None:
        nums.add(int(facts["batterRunsAfter"]))
    if facts.get("result"):
        for raw_num in _DIGIT_RE.findall(str(facts["result"])):
            nums.add(int(raw_num))
    return nums


def _involved_names(facts: dict[str, Any]) -> set[str]:
    names = {
        str(facts.get("batter") or ""),
        str(facts.get("nonStriker") or ""),
        str(facts.get("bowler") or ""),
    }
    wicket = facts.get("wicket")
    if isinstance(wicket, dict):
        for k in ("playerOut", "bowler", "fielder"):
            if wicket.get(k):
                names.add(str(wicket[k]))
    return {n for n in names if n}


def _check_player_roles(low: str, facts: dict[str, Any]) -> str | None:
    """Reject reversed batter/bowler attribution while preserving valid cricket notation."""
    batter_last = _last_name(str(facts.get("batter") or "")).lower()
    bowler_last = _last_name(str(facts.get("bowler") or "")).lower()
    if not batter_last or not bowler_last or batter_last == bowler_last:
        return None
    bt = re.escape(batter_last)
    bw = re.escape(bowler_last)
    wicket = facts.get("wicket")
    player_out_last = (
        _last_name(str(wicket.get("playerOut") or "")).lower() if isinstance(wicket, dict) else ""
    )

    # 1. Bowler performing batting/scoring actions or treated as the striker.
    bowler_batting_verbs = (
        r"hits?(?!\s+\d+\.\d+)|hit|smashes?|smashed|blasts?|blasted|launches?|launched|"
        r"lofts?|lofted|"
        r"clears?|cleared|slogs?|slogged|hammers?|hammered|finds?|found|"
        r"pushes?|pushed|nudges?|nudged|works?|worked|guides?|guided|flicks?|flicked|"
        r"punches?|punched|cracks?|cracked|belts?|belted|clubs?|clubbed|heaves?|heaved|"
        r"hoists?|hoisted|steers?|steered|places?|placed|clips?|clipped|tucks?|tucked|"
        r"collects?|collected|scores?|scored|reaches?|reached|moves?\s+(?:to|onto)|"
        r"faces?|faced|bats?|batted|blocks?|blocked|defends?|defended|plays?|played|"
        r"pulls?|pulled|cuts?|cut|sweeps?|swept|drives?|drove|driven|"
        r"picks?\s+up\s+(?:\d+|one|two|three|four|six|a\s+(?:single|double|triple|four|six|run))"
        r"(?!\s*(?:wickets?|wkts?|scalps?))|"
        r"picked\s+up\s+(?:\d+|one|two|three|four|six|a\s+(?:single|double|triple|four|six|run))"
        r"(?!\s*(?:wickets?|wkts?|scalps?))|"
        r"(?:takes?|took|gets?|got|claims?|claimed)\s+"
        r"(?:a\s+|the\s+)?(?:\d+|one|two|three|four|six|single|double|triple|boundary|runs?)"
        r"(?!\s*(?:wickets?|wkts?|scalps?|extras?|wides?|no[\s-]balls?|byes?|leg[\s-]byes?))|"
        r"(?:adds?|added)\s+"
        r"(?:a\s+|the\s+)?(?:\d+|one|two|three|four|six|single|double|triple|boundary|runs?)"
        r"(?!\s*(?:wickets?|wkts?|extras?|wides?|no[\s-]balls?|byes?|leg[\s-]byes?|dot))"
    )
    # Neutralize noun phrases where an extra is the subject (e.g., "A wide against Wetherby adds 1")
    # before testing bowler-as-batter verb attribution.
    role_text = re.sub(
        rf"\b(?:wide|no[\s-]ball|bye|leg[\s-]bye)(?:\s+extra)?\s+(?:by|from|against)\s+{bw}\b",
        "extra",
        low,
    )
    if re.search(rf"\b{bw}\s+(?:{bowler_batting_verbs})\b", role_text):
        return "reversed_player_role"
    # "Mthembu strikes!" is valid on a wicket; "Mthembu strikes a four / off Deshmukh" is reversed.
    if wicket is None and re.search(rf"\b{bw}\s+(?:strikes?|struck)\b", low):
        return "reversed_player_role"
    if re.search(
        rf"\b{bw}\s+(?:strikes?|struck)\s+(?:a\s+|the\s+)?"
        r"(?:four|six|boundary|single|double|triple|runs?|\d+|one|two|three|it|that|this|off)\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(rf"\boff\s+{bt}(?!['\u2019]s\s+bat)\b", low):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:four|six|boundary|single|double|triple|runs?)\s+"
        rf"(?:for|to|scored\s+by|hit\s+by|struck\s+by|smashed\s+by|collected\s+by|added\s+by)\s+{bw}\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:scored|hit|struck|smashed|blasted|collected|added)\s+by\s+{bw}\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:dot|ball|delivery|single|double|triple|four|six|boundary)\s+to\s+{bw}\b", low
    ):
        return "reversed_player_role"
    if re.search(rf"\b{bw}['\u2019]s\s+(?:bat|batting|innings|shot|stroke|knock)\b", low):
        return "reversed_player_role"
    if re.search(rf"\b{bt}['\u2019]s\s+(?:delivery|ball|over|bowling|spell)\b", low):
        return "reversed_player_role"

    # 2. Batter performing bowling/wicket-taking actions or bowler marked dismissed.
    batter_bowling_verbs = (
        r"bowls?|delivers?|delivered|concedes?|conceded|"
        rf"dismisses?|dismissed\s+(?:{bw}\b|him\b|her\b|the\b)|"
        r"removes?|removed|traps?|trapped|beats?|beaten|skittles?|skittled|"
        r"cleans?\s+up|cleaned\s+up|sends?\s+down|"
        rf"keeps?\s+{bw}|kept\s+{bw}|"
        r"takes?\s+(?:the\s+|a\s+)?wicket|gets?\s+(?:the\s+|a\s+)?wicket|"
        r"picks?\s+up\s+(?:the\s+|a\s+)?wicket|claims?\s+(?:the\s+|a\s+)?wicket|"
        rf"(?:takes?|gets?|claims?|bowls?)\s+{bw}"
    )
    if re.search(rf"\b{bt}\s+(?:{batter_bowling_verbs})\b", low):
        return "reversed_player_role"
    if re.search(rf"\b{bt}\s+bowled\s+(?:a\s+|the\s+|to\s+|{bw}\b)", low):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:dot(?:\s+ball)?|ball|delivery|over|wide|no[\s-]ball)\s+(?:from|bowled\s+by)\s+{bt}\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:wide|no[\s-]ball|runs?|extras?)\s+(?:called\s+|signaled\s+)?against\s+{bt}\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(
        rf"\b(?:bowls?|bowled|delivers?|delivered)\s+(?:[\w-]+\s+){{0,4}}to\s+{bw}\b", low
    ):
        return "reversed_player_role"
    if player_out_last != bowler_last and re.search(
        rf"\b{bw}\s+(?:is\s+|was\s+|gets?\s+)?(?:out|dismissed|bowled|caught|lbw|stumped|departs|gone|falls|run[\s-]out)\b",
        low,
    ):
        return "reversed_player_role"
    if re.search(rf"\b{bt}\s+(?:keeps?|restricts?|denies?|ties?\s+down)\s+{bw}\b", low):
        return "reversed_player_role"
    return None


def validate_commentary(text: str, facts: dict[str, Any]) -> tuple[bool, str | None]:
    """Validate one generated commentary line strictly against its delivery facts.

    Returns `(True, None)` when accepted or `(False, reason_code)` when rejected.
    """
    if not isinstance(text, str):
        return False, "not_string"
    cleaned = text.strip()
    if not cleaned:
        return False, "empty"
    if len(cleaned) > MAX_COMMENTARY_LENGTH:
        return False, "too_long"
    if "\n" in cleaned or "\r" in cleaned or "\t" in cleaned:
        return False, "multiline"
    if _MARKUP_RE.search(cleaned):
        return False, "markup"

    low = cleaned.lower()
    for pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(cleaned):
            return False, "unsupported_description"

    words = [w.lower() for w in _WORD_RE.findall(cleaned)]
    for w in words:
        if w in _FORBIDDEN_WORDS:
            return False, "unsupported_description"

    # Wicket consistency.
    wicket = facts.get("wicket")
    wicket_match = _WICKET_WORDS.search(cleaned)
    if wicket is None and wicket_match is not None:
        return False, "false_wicket"
    if isinstance(wicket, dict):
        kind = str(wicket.get("kind") or "")
        if kind != "bowled" and re.search(r"\bbowled\b", low):
            return False, "wrong_dismissal"
        if kind != "caught" and re.search(r"\bcaught\b", low):
            return False, "wrong_dismissal"
        if kind != "lbw" and re.search(r"\blbw\b", low):
            return False, "wrong_dismissal"
        if kind != "stumped" and re.search(r"\bstumped\b", low):
            return False, "wrong_dismissal"
        if kind != "run_out" and re.search(r"\brun[\s-]out\b", low):
            return False, "wrong_dismissal"
        if kind == "run_out":
            bowler_last = _last_name(str(facts.get("bowler") or "")).lower()
            if bowler_last and re.search(
                rf"\b{re.escape(bowler_last)}\b\s+(takes|gets|strikes|dismisses|picks up|removes)",
                low,
            ):
                return False, "run_out_bowler_credit"

    # Boundary consistency (4 runs without boundary=4 must NOT be called a boundary/four).
    boundary = facts.get("boundary")
    if re.search(r"\bsix\b|\bmaximum\b", low) and boundary != 6:
        return False, "wrong_boundary"
    if re.search(r"\bfour\b", low) and boundary != 4:
        return False, "wrong_boundary"
    if re.search(r"\bboundary\b", low) and boundary not in (4, 6):
        return False, "wrong_boundary"

    # Legal / extra consistency.
    extra_type = str(facts.get("extraType", "none"))
    runs_off_bat = int(facts.get("runsOffBat", 0))
    if re.search(r"\bwide\b", low) and extra_type != "wide":
        return False, "wrong_extra"
    if re.search(r"\bno[\s-]ball\b", low) and extra_type != "no_ball":
        return False, "wrong_extra"
    if re.search(r"\bleg[\s-]bye\b", low) and extra_type != "leg_bye":
        return False, "wrong_extra"
    if re.search(r"\bbye\b", low) and extra_type not in ("bye", "leg_bye"):
        return False, "wrong_extra"
    if re.search(r"\bfree[\s-]hit\b", low) and not facts.get("isFreeHit"):
        return False, "wrong_free_hit"
    if extra_type == "no_ball" and re.search(r"\blegal delivery\b|\blegal ball\b", low):
        return False, "wrong_legal"
    if extra_type == "wide" and re.search(r"\blegal delivery\b|\blegal ball\b", low):
        return False, "wrong_legal"
    # Never credit the batter for runs scored entirely as extras (wide, bye, leg_bye, pure no-ball).
    batter_last_ext = _last_name(str(facts.get("batter") or "")).lower()
    if extra_type in ("wide", "bye", "leg_bye") and runs_off_bat == 0 and batter_last_ext:
        bt_ext = re.escape(batter_last_ext)
        extra_bat_re = (
            rf"\b{bt_ext}\s+(?:scores?|scored|adds?|added|hits?|hit|strikes?|struck|"
            r"takes?|took|collects?|collected|claims?|claimed|smashes?|smashed|"
            r"blasts?|blasted|cracks?|cracked|finds?|found|gets?|got|"
            r"picks?\s+up|picked\s+up|reaches?|reached)\b"
        )
        if (
            re.search(extra_bat_re, low)
            or re.search(rf"\b(?:four|six|boundary|runs?)\s+(?:for|to|by)\s+{bt_ext}\b", low)
            or re.search(r"(?<!\bnot\s)\boff\s+the\s+bat\b", low)
        ):
            return False, "wide_batter_credit" if extra_type == "wide" else "extra_batter_credit"
    if extra_type == "no_ball" and runs_off_bat == 0 and batter_last_ext:
        bt_ext = re.escape(batter_last_ext)
        if re.search(
            rf"\b{bt_ext}\s+(?:scores?|scored|hits?|hit|strikes?|struck|adds?|added|"
            r"takes?|took|collects?|collected|smashes?|smashed|cracks?|cracked)\b",
            low,
        ) or re.search(r"(?<!\bnot\s)\boff\s+the\s+bat\b", low):
            return False, "no_ball_batter_credit"
    if extra_type == "leg_bye" and not re.search(r"\bleg[\s-]byes?\b", low):
        return False, "missing_extra_type"
    if extra_type == "bye" and not re.search(r"\bbyes?\b", low):
        return False, "missing_extra_type"
    if extra_type == "wide" and not re.search(r"\bwides?\b", low):
        return False, "missing_extra_type"
    if extra_type == "no_ball" and not re.search(
        r"\b(?:no[\s-]balls?|illegal\s+(?:ball|delivery))\b", low
    ):
        return False, "missing_extra_type"

    # Single-run vs dot vs multi-run word checks for ordinary bat deliveries.
    total_runs = int(facts.get("totalRuns", 0))
    if total_runs == 0 and re.search(r"\b(single|double|triple|four|six)\b", low):
        return False, "wrong_runs"
    if re.search(r"\bsingle\b", low) and int(facts.get("runsOffBat", 0)) != 1 and total_runs != 1:
        return False, "wrong_runs"
    if re.search(r"\bdouble\b", low) and total_runs != 2:
        return False, "wrong_runs"
    if re.search(r"\btriple\b", low) and total_runs != 3:
        return False, "wrong_runs"
    if re.search(r"\bscoreless\b|\bdot ball\b|\bno run\b", low) and total_runs > 0:
        return False, "wrong_runs"

    # Numeric validation against this delivery's allowed numbers.
    allowed_nums = _allowed_numbers(facts)
    for raw_num in _DIGIT_RE.findall(cleaned):
        val = int(raw_num)
        if val not in allowed_nums:
            return False, "wrong_number"
    for w in words:
        if w in _WORD_TO_NUM:
            val = _WORD_TO_NUM[w]
            # "four"/"six" already validated above as boundary; skip if boundary matches.
            if w in ("four", "six") and boundary == val:
                continue
            if val not in allowed_nums:
                return False, "wrong_number_word"

    # Explicit "<number> run(s)" phrases must match this delivery's runs (not over/ball numbers).
    allowed_run_vals = {
        total_runs,
        int(facts.get("runsOffBat", 0)),
        int(facts.get("extraRuns", 0)),
    }
    # Exclude the verbatim engine-generated result string so winning margins like "won by 7 runs"
    # are allowed without loosening per-ball "<N> runs" checks elsewhere in the sentence.
    run_phrase_text = low.replace(str(facts["result"]).lower(), "") if facts.get("result") else low
    for m in re.finditer(r"\b([a-z]+|\d+)\s+(?:more\s+|extra\s+)?runs?\b", run_phrase_text):
        token = m.group(1)
        if token.isdigit():
            val = int(token)
        elif token in _WORD_TO_NUM:
            val = _WORD_TO_NUM[token]
        else:
            continue
        if val not in allowed_run_vals:
            return False, "wrong_runs"

    # Score vs batter run attribution check: disallow "<score_runs> for <batter>" unless equal.
    score_runs = int(facts["scoreAfter"]["runs"])
    batter_runs = facts.get("batterRunsAfter")
    batter_last = _last_name(str(facts.get("batter") or "")).lower()
    if (
        batter_last
        and batter_runs is not None
        and score_runs != batter_runs
        and re.search(rf"\b{score_runs}\b\s+(for|by)\s+{re.escape(batter_last)}\b", low)
    ):
        return False, "score_as_batter_runs"

    role_error = _check_player_roles(low, facts)
    if role_error is not None:
        return False, role_error

    # Reject references to roster players not involved in this delivery.
    involved = _involved_names(facts)
    involved_last = {_last_name(n).lower() for n in involved}
    involved_full = {n.lower() for n in involved}
    for player_name in _ALL_PLAYERS.values():
        p_full = player_name.lower()
        p_last = _last_name(player_name).lower()
        if p_full in involved_full or p_last in involved_last:
            continue
        if p_full in low or (len(p_last) >= 4 and re.search(rf"\b{re.escape(p_last)}\b", low)):
            return False, "wrong_player"

    # Match-result claim check.
    if facts.get("result") is None and re.search(
        r"\b(wins the match|win the match|won the match|match tied|tie match)\b", low
    ):
        return False, "wrong_result"

    return True, None


def validate_batch_response(
    data: dict[str, Any],
    expected_seqs: list[int],
    facts_by_seq: dict[int, dict[str, Any]],
) -> tuple[dict[int, str], dict[int, str]]:
    """Validate structured batch output supporting partial recovery.

    Returns `(valid_by_seq, invalid_reasons_by_seq)`.
    Duplicate seq entries in the output are both rejected as ambiguous.
    Unexpected seqs are ignored safely.
    """
    items = data.get("items")
    if not isinstance(items, list):
        return {}, {s: "malformed_batch" for s in expected_seqs}

    expected_set = set(expected_seqs)
    seen_counts: dict[int, int] = {}
    candidates: dict[int, str] = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        # Accept compact keys {"s", "c"} and legacy keys {"seq", "commentary"}.
        raw_seq = entry.get("s") if "s" in entry else entry.get("seq")
        raw_text = entry.get("c") if "c" in entry else entry.get("commentary")
        if not isinstance(raw_seq, int) or isinstance(raw_seq, bool):
            continue
        if raw_seq not in expected_set:
            continue
        seen_counts[raw_seq] = seen_counts.get(raw_seq, 0) + 1
        if isinstance(raw_text, str):
            candidates[raw_seq] = raw_text.strip()

    valid: dict[int, str] = {}
    invalid: dict[int, str] = {}
    for seq in expected_seqs:
        count = seen_counts.get(seq, 0)
        if count == 0:
            invalid[seq] = "missing_item"
            continue
        if count > 1:
            invalid[seq] = "duplicate_seq"
            continue
        text = candidates.get(seq)
        if text is None:
            invalid[seq] = "missing_text"
            continue
        ok, reason = validate_commentary(text, facts_by_seq[seq])
        if ok:
            valid[seq] = text
        else:
            invalid[seq] = reason or "validation_failed"
    return valid, invalid
