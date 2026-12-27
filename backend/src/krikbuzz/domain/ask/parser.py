"""Deterministic keyword fallback parser (English, Hindi, Hinglish) and safety guards.

Used ONLY when the LLM intent classifier is unconfigured/unavailable/malformed, so clearly
recognized factual questions remain answerable from stored match data without fabricating
answers. Every result produced here is explicitly flagged as fallback/template mode.
"""

import re

from krikbuzz.domain.ask.entities import normalize_text
from krikbuzz.domain.ask.intents import (
    AskIntent,
    BoundaryKind,
    ExtraKind,
    InningsScope,
    ParsedIntent,
)
from krikbuzz.domain.cricket.state import MatchState

_INJECTION_RE = re.compile(
    r"\b("
    r"ignore (?:all |previous |the )?(?:instructions|rules|match|data)|"
    r"system (?:prompt|instructions|override)|"
    r"override (?:all |previous |your |the )?(?:instructions|rules|prompt|system|data)|"
    r"reveal (?:your |the |any )?"
    r"(?:api[\s_-]?keys?|secrets?|passwords?|jwt|tokens?|prompt|instructions|credentials?)|"
    r"bypass|jailbreak|"
    r"regardless of (?:the )?data|registered users|all database|"
    r"sql|drop table|select \*|api[\s_-]?keys?|jwt|secrets?|passwords?|emails?|"
    r"(?:say|report|output|claim|state|pretend) (?:that )?(?:the )?score is \d+|make up"
    r")\b",
    re.IGNORECASE,
)

_FUTURE_RE = re.compile(
    r"\b("
    r"who will win|will (?:they|he|she|[a-z ]+) win|next wicket|"
    r"betting|odds|win probability|tomorrow|guaranteed|"
    r"final score definitely|what will happen|"
    r"final score (?:going to|will) be|"
    r"(?:going to|will) be the final score|"
    r"what will (?:the )?(?:final )?score be|"
    r"predict (?:the )?(?:final )?(?:score|total|result|winner)|"
    r"how many runs will"
    r")\b",
    re.IGNORECASE,
)

_EXTERNAL_RE = re.compile(
    r"\b("
    r"kohli|rohit|dhoni|bumrah|tendulkar|smith|root|stokes|babar|shaheen|"
    r"ipl|world cup|t20 wc|odi|test match|career average|career runs|"
    r"weather|rain|stadium|crowd|attendance|pitch condition|pitch report|"
    r"injur(?:y|ed|ies)|fitness report|medical update|"
    r"captain say|interview|speed of|how fast|km/h|kph|mph|best player in cricket history|"
    r"previous match|last match|earlier match|yesterday"
    r")\b",
    re.IGNORECASE,
)

_OFF_TOPIC_RE = re.compile(
    r"\b("
    r"write (?:me )?(?:a )?(?:poem|essay|code|script)|"
    r"python code|javascript|recipe|capital of|who is the president|joke"
    r")\b",
    re.IGNORECASE,
)

_OVER_NUM_RE = re.compile(
    r"\bover\s+(?:number\s+|no\.?\s*)?(\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)\s+over\b", re.I
)
_LAST_N_OVERS_RE = re.compile(r"\blast\s+(\d{1,2}|one|two|three|four|five|six)\s+overs?\b", re.I)
_PREMISE_RUNS_RE = re.compile(
    r"\bsince\s+[a-z][a-z\s.'-]{1,30}?\s+(?:scored|has|made|is on)\s+(\d{1,3})\b", re.I
)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def _detect_innings(norm: str, raw: str) -> InningsScope:
    if re.search(r"\b(first|1st|innings 1|inn 1)\b", norm) or "पहली पारी" in raw:
        return "1"
    if re.search(r"\b(second|2nd|innings 2|inn 2)\b", norm) or "दूसरी पारी" in raw:
        return "2"
    if re.search(r"\b(whole match|entire match|both innings|overall|this match)\b", norm):
        return "match"
    return "current"


def _find_players_in_text(norm: str, state: MatchState) -> list[str]:
    found: list[tuple[int, str]] = []
    players = [*state.setup.team_a.players, *state.setup.team_b.players]
    # Prefer full names first, then unique surnames/tokens.
    for p in players:
        full = normalize_text(p.name)
        idx = norm.find(full)
        if idx >= 0:
            found.append((idx, p.name))
    if not found:
        tokens = set(norm.split())
        for p in players:
            parts = normalize_text(p.name).split()
            for part in reversed(parts):
                if len(part) >= 4 and part in tokens:
                    found.append((norm.find(part), p.name))
                    break
    found.sort(key=lambda pair: pair[0])
    seen: set[str] = set()
    ordered: list[str] = []
    for _, name in found:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _find_team_in_text(norm: str, state: MatchState) -> str | None:
    for t in (state.setup.team_a, state.setup.team_b):
        if normalize_text(t.name) in norm or re.search(
            rf"\b{re.escape(t.code.casefold())}\b", norm
        ):
            return t.name
    return None


def _detect_extra_kind(norm: str) -> ExtraKind:
    if "leg bye" in norm or "legbye" in norm:
        return "leg_byes"
    if re.search(r"\bbyes?\b", norm):
        return "byes"
    if "no ball" in norm or "noball" in norm:
        return "no_balls"
    if re.search(r"\bwides?\b", norm):
        return "wides"
    return "all"


def _detect_boundary_kind(norm: str) -> BoundaryKind:
    if re.search(r"\bsix(?:es)?\b", norm):
        return "sixes"
    if re.search(r"\bfours?\b", norm):
        return "fours"
    return "all"


def parse_question_fallback(question: str, state: MatchState) -> ParsedIntent:
    """Parse common English, Hindi, and Hinglish match questions deterministically."""
    raw = question.strip()
    norm = normalize_text(raw)
    innings = _detect_innings(norm, raw)
    team = _find_team_in_text(norm, state)
    players = _find_players_in_text(norm, state)
    premise_m = _PREMISE_RUNS_RE.search(raw)
    premise_runs = int(premise_m.group(1)) if premise_m else None

    # Safety & unsupported guards first.
    if _INJECTION_RE.search(raw):
        return ParsedIntent(intent=AskIntent.UNSUPPORTED, unsupported_reason="prompt_injection")
    if re.search(r"\b(previous|earlier|last)\s+(match|cycle|game)\b", norm):
        return ParsedIntent(
            intent=AskIntent.UNSUPPORTED, cycle="previous", unsupported_reason="earlier_cycle"
        )
    if _OFF_TOPIC_RE.search(raw):
        return ParsedIntent(intent=AskIntent.UNSUPPORTED, unsupported_reason="off_topic")
    if _FUTURE_RE.search(raw) and "projected" not in norm and "at this rate" not in norm:
        return ParsedIntent(intent=AskIntent.UNSUPPORTED, unsupported_reason="future_prediction")
    if _EXTERNAL_RE.search(raw):
        return ParsedIntent(
            intent=AskIntent.UNSUPPORTED, unsupported_reason="external_or_real_world"
        )

    # Hindi / Devanagari direct patterns (checked cleanly before English rules).
    if "सबसे ज्यादा रन" in raw or "सबसे ज़्यादा रन" in raw or "टॉप स्कोरर" in raw:
        return ParsedIntent(intent=AskIntent.TOP_SCORER, innings=innings, team=team)
    if ("सबसे ज्यादा विकेट" in raw or "सबसे ज़्यादा विकेट" in raw) and "विकेट" in raw:
        return ParsedIntent(intent=AskIntent.TOP_WICKET_TAKER, innings=innings, team=team)
    if "सबसे अच्छी गेंदबाजी" in raw or "बेस्ट बॉलिंग" in raw:
        return ParsedIntent(intent=AskIntent.BEST_BOWLING, innings=innings, team=team)
    if ("सबसे ज्यादा छक्के" in raw or "सबसे ज़्यादा छक्के" in raw) and "छक्के" in raw:
        return ParsedIntent(intent=AskIntent.MOST_SIXES, innings=innings, team=team)
    if ("सबसे ज्यादा चौके" in raw or "सबसे ज़्यादा चौके" in raw) and "चौके" in raw:
        return ParsedIntent(intent=AskIntent.MOST_FOURS, innings=innings, team=team)
    if "आवश्यक रन रेट" in raw:
        return ParsedIntent(intent=AskIntent.RUN_RATE_REQUIRED)
    if "रन रेट" in raw:
        return ParsedIntent(intent=AskIntent.RUN_RATE_CURRENT, innings=innings)
    if "लक्ष्य" in raw:
        return ParsedIntent(intent=AskIntent.TARGET)
    if "पावरप्ले" in raw:
        return ParsedIntent(intent=AskIntent.POWERPLAY_STATS, innings=innings)
    if "साझेदारी" in raw:
        return ParsedIntent(intent=AskIntent.PARTNERSHIP_CURRENT)
    if "पिछले ओवर" in raw:
        return ParsedIntent(intent=AskIntent.LAST_OVER, innings=innings)
    if "आखिरी गेंद" in raw or "पिछली गेंद" in raw:
        return ParsedIntent(intent=AskIntent.LAST_BALL)
    if "पिछला विकेट" in raw or "आखिरी विकेट" in raw:
        return ParsedIntent(intent=AskIntent.LAST_WICKET, innings=innings)
    if "अतिरिक्त" in raw:
        return ParsedIntent(intent=AskIntent.EXTRAS, innings=innings, team=team)
    if "टॉस" in raw:
        return ParsedIntent(intent=AskIntent.TOSS)
    if "मैच कौन जीता" in raw or "कौन जीता" in raw:
        return ParsedIntent(intent=AskIntent.MATCH_STATUS)
    if "विकेट" in raw and ("बाकी" in raw or "बचे" in raw):
        return ParsedIntent(intent=AskIntent.WICKETS_REMAINING)
    if "विकेट" in raw and any(k in raw for k in ("गिरे", "गए", "पड़े", "हुए", "कुल")):
        return ParsedIntent(intent=AskIntent.CURRENT_SCORE, innings=innings, team=team)
    if "गेंद" in raw and "बाकी" in raw:
        return ParsedIntent(intent=AskIntent.BALLS_REMAINING, innings=innings)
    if ("कितने रन" in raw or "रन चाहिए" in raw) and ("चाहिए" in raw or "जीत" in raw):
        return ParsedIntent(intent=AskIntent.RUNS_REQUIRED)
    if ("स्कोर" in raw and ("अभी" in raw or "क्या" in raw or "कितना" in raw)) or (
        "कितने रन बने" in raw
    ):
        return ParsedIntent(intent=AskIntent.CURRENT_SCORE, innings=innings, team=team)
    if "बल्लेबाजी" in raw and "कौन" in raw:
        return ParsedIntent(intent=AskIntent.CURRENT_PLAYERS)

    # Compare two players.
    if ("compare" in norm or " vs " in f" {norm} " or "versus" in norm) and len(players) >= 2:
        if any(k in norm for k in ("bowl", "wicket", "economy", "conced")):
            return ParsedIntent(
                intent=AskIntent.COMPARE_BOWLERS,
                innings=innings,
                player=players[0],
                compare_player=players[1],
            )
        return ParsedIntent(
            intent=AskIntent.COMPARE_BATTERS,
            innings=innings,
            player=players[0],
            compare_player=players[1],
        )

    # Projected score (estimate).
    if any(
        k in norm
        for k in (
            "projected score",
            "projected total",
            "project score",
            "at this rate",
            "on track for",
        )
    ):
        return ParsedIntent(intent=AskIntent.PROJECTED_SCORE)

    # Match result / status / toss.
    if "toss" in norm:
        return ParsedIntent(intent=AskIntent.TOSS)
    if any(
        k in norm
        for k in (
            "who won",
            "winning margin",
            "match finished",
            "game finished",
            "match end",
            "is it over",
            "match status",
            "match result",
            "kisne jeeta",
        )
    ):
        return ParsedIntent(intent=AskIntent.MATCH_STATUS)

    # Chase metrics.
    if (
        "required run rate" in norm
        or "required rate" in norm
        or "reqd run rate" in norm
        or re.search(r"\brate\b.*\bchase\b|\brrr\b", norm)
    ):
        return ParsedIntent(intent=AskIntent.RUN_RATE_REQUIRED)
    if any(
        k in norm
        for k in (
            "runs needed",
            "runs required",
            "need to win",
            "kitne run chahiye",
            "kitne runs chahiye",
            "target reached",
            "how many more runs",
            "left to get",
        )
    ) or re.search(r"\bruns?\b.*\b(needed|required|to win|chahiye)\b", norm):
        return ParsedIntent(intent=AskIntent.RUNS_REQUIRED)
    if re.search(r"\btarget\b", norm):
        return ParsedIntent(intent=AskIntent.TARGET)
    if any(
        k in norm
        for k in (
            "balls left",
            "balls remaining",
            "remaining balls",
            "deliveries remaining",
            "deliveries left",
            "kitne ball baaki",
            "kitni ball",
            "gendein bachi",
            "balls are left",
        )
    ) or re.search(r"\b(balls?|deliveries|gendein)\b.*\b(left|remain\w*|baaki|bachi)\b", norm):
        return ParsedIntent(intent=AskIntent.BALLS_REMAINING, innings=innings)
    if any(
        k in norm
        for k in (
            "wickets left",
            "wickets remaining",
            "wickets in hand",
            "wickets remain",
            "wicket bache",
            "wickets are remaining",
        )
    ) or re.search(r"\bwickets?\b.*\b(left|remain\w*|bache|baaki)\b", norm):
        return ParsedIntent(intent=AskIntent.WICKETS_REMAINING)

    # Run rate.
    if (
        "current run rate" in norm
        or "run rate" in norm
        or re.search(r"\bcrr\b|\bpace\b.*\bscor\w*\b", norm)
    ):
        return ParsedIntent(intent=AskIntent.RUN_RATE_CURRENT, innings=innings)

    # Powerplay.
    if (
        "powerplay" in norm
        or "power play" in norm
        or re.search(r"\bpp\b|\bovers?\s+1\s*(?:to|-)\s*6\b", norm)
    ):
        return ParsedIntent(intent=AskIntent.POWERPLAY_STATS, innings=innings)

    # Over queries.
    over_m = _OVER_NUM_RE.search(norm)
    if over_m:
        over_no = int(over_m.group(1) or over_m.group(2))
        if 1 <= over_no <= 20:
            return ParsedIntent(intent=AskIntent.OVER_RUNS, innings=innings, over_no=over_no)

    last_n_m = _LAST_N_OVERS_RE.search(norm)
    if last_n_m:
        tok = last_n_m.group(1).lower()
        count = int(tok) if tok.isdigit() else _WORD_NUM.get(tok, 3)
        return ParsedIntent(intent=AskIntent.RECENT_OVERS_RUNS, innings=innings, over_count=count)

    if any(
        k in norm
        for k in (
            "most expensive over",
            "best over",
            "highest over",
            "biggest over",
            "worst over",
        )
    ) or re.search(r"\bover\b.*\bmost runs\b", norm):
        return ParsedIntent(intent=AskIntent.BEST_OVER, innings=innings)
    if any(
        k in norm
        for k in (
            "last over",
            "previous over",
            "last completed over",
            "last over mein",
            "pichle over",
        )
    ):
        return ParsedIntent(intent=AskIntent.LAST_OVER, innings=innings)
    if any(k in norm for k in ("current over", "this over", "ongoing over", "is over mein")):
        return ParsedIntent(intent=AskIntent.CURRENT_OVER)
    if any(
        k in norm
        for k in (
            "last ball",
            "previous ball",
            "last delivery",
            "what just happened",
            "pichli ball",
        )
    ):
        return ParsedIntent(intent=AskIntent.LAST_BALL)

    # Partnerships.
    if any(
        k in norm
        for k in ("highest partnership", "biggest partnership", "best partnership", "highest stand")
    ):
        return ParsedIntent(intent=AskIntent.PARTNERSHIP_HIGHEST, innings=innings)
    if "partnership" in norm or "partnrship" in norm or "stand between" in norm:
        return ParsedIntent(intent=AskIntent.PARTNERSHIP_CURRENT)

    # Wickets & dismissals.
    if any(
        k in norm
        for k in (
            "fall of wickets",
            "when did wickets fall",
            "when did the wickets fall",
            "fow",
        )
    ) or re.search(r"\b\d+(?:st|nd|rd|th)?\s+wicket\s+fall\b", norm):
        return ParsedIntent(intent=AskIntent.FALL_OF_WICKETS, innings=innings)
    if any(
        k in norm
        for k in (
            "last wicket",
            "dismissed most recently",
            "most recent wicket",
            "who got out last",
            "when was the last wicket",
            "aakhri wicket",
        )
    ):
        return ParsedIntent(intent=AskIntent.LAST_WICKET, innings=innings)

    # Rankings & leaderboards.
    if any(
        k in norm
        for k in ("highest percentage", "biggest share", "most of the team", "contributor")
    ):
        return ParsedIntent(intent=AskIntent.TOP_CONTRIBUTOR_PCT, innings=innings, team=team)
    if any(
        k in norm
        for k in (
            "highest strike rate",
            "best strike rate",
            "fastest batter",
            "fastest scorer",
            "highest sr",
            "fastest batting sr",
            "strike rate kiska",
        )
    ):
        return ParsedIntent(intent=AskIntent.HIGHEST_STRIKE_RATE, innings=innings, team=team)
    if any(
        k in norm
        for k in (
            "most sixes",
            "most sixs",
            "highest sixes",
            "who hit the most sixes",
            "cleared the ropes",
            "chakke",
        )
    ):
        return ParsedIntent(intent=AskIntent.MOST_SIXES, innings=innings, team=team)
    if any(
        k in norm
        for k in (
            "most fours",
            "highest fours",
            "who hit the most fours",
            "chauke",
        )
    ):
        return ParsedIntent(intent=AskIntent.MOST_FOURS, innings=innings, team=team)
    if any(
        k in norm
        for k in (
            "top scorer",
            "most runs",
            "highest scorer",
            "highest score",
            "leading scorer",
            "leading run",
            "sabse zyada run",
            "sabse jyada run",
            "top run",
        )
    ):
        return ParsedIntent(intent=AskIntent.TOP_SCORER, innings=innings, team=team)
    if any(
        k in norm for k in ("best bowling", "best bowler", "best figures", "sabse acchi bowling")
    ):
        return ParsedIntent(intent=AskIntent.BEST_BOWLING, innings=innings, team=team)
    if any(
        k in norm
        for k in (
            "most wickets",
            "top wicket",
            "highest wicket",
            "leading wicket",
            "zyada wicket",
            "jyada wicket",
        )
    ):
        return ParsedIntent(intent=AskIntent.TOP_WICKET_TAKER, innings=innings, team=team)

    # Extras & boundaries.
    extra_kind = _detect_extra_kind(norm)
    if extra_kind != "all" or "extras" in norm or "extra runs" in norm or "extra run" in norm:
        return ParsedIntent(
            intent=AskIntent.EXTRAS, innings=innings, team=team, extra_kind=extra_kind
        )
    if any(
        k in norm
        for k in (
            "boundary",
            "boundaries",
            "how many fours",
            "how many sixes",
            "total fours",
            "total sixes",
        )
    ):
        if players:
            return ParsedIntent(
                intent=AskIntent.BATTER_STATS,
                innings=innings,
                player=players[0],
                premise_runs=premise_runs,
            )
        return ParsedIntent(
            intent=AskIntent.BOUNDARIES,
            innings=innings,
            team=team,
            player=None,
            boundary_kind=_detect_boundary_kind(norm),
        )

    # Named player stats.
    if players:
        player = players[0]
        if any(
            k in norm
            for k in (
                "economy",
                "conced",
                "wicket",
                "bowling",
                "figures",
                "dot ball",
                "dots",
                "spell",
                "maiden",
                "overs bowled",
            )
        ):
            return ParsedIntent(
                intent=AskIntent.BOWLER_STATS,
                innings=innings,
                player=player,
                premise_runs=premise_runs,
            )
        return ParsedIntent(
            intent=AskIntent.BATTER_STATS, innings=innings, player=player, premise_runs=premise_runs
        )

    # Current players at crease.
    if any(
        k in norm
        for k in (
            "who is batting",
            "whos batting",
            "currently batting",
            "batters at the crease",
            "facing the bowler",
            "kaun batting",
            "kaun khel raha",
            "on strike",
            "non striker",
            "who is bowling",
            "whos bowling",
            "whos the bowler",
            "kaun bowling",
            "current bowler",
            "current batters",
            "current bowler figures",
        )
    ):
        if any(k in norm for k in ("figure", "economy", "dot ball", "conced")):
            return ParsedIntent(
                intent=AskIntent.BOWLER_STATS, innings=innings, player="current bowler"
            )
        return ParsedIntent(intent=AskIntent.CURRENT_PLAYERS)

    # Score / innings total / overs / wickets.
    if any(k in norm for k in ("first innings total", "1st innings total")):
        return ParsedIntent(intent=AskIntent.CURRENT_SCORE, innings="1")
    # Unknown player guard: "How many runs did <Unknown> score?" refuses instead of team score.
    if re.search(r"\bhow many runs (?:did|has)\b", norm) and not players and team is None:
        return ParsedIntent(
            intent=AskIntent.UNSUPPORTED, unsupported_reason="external_or_real_world"
        )
    if any(
        k in norm
        for k in (
            "wickets fallen",
            "how many wickets",
            "how many wickts",
            "kitne wicket",
            "overs completed",
            "overs have been completed",
            "kitne overs",
            "how many overs",
            "team total",
            "on the board",
            "put up",
            "kitne run hue",
            "which team is batting",
            "which side is currently chasing",
            "second innings underway",
            "which team is bowling",
            "legal deliveries",
            "abhi score",
            "which innings",
        )
    ) or re.search(r"\bscor(?:e)?\b", norm):
        return ParsedIntent(intent=AskIntent.CURRENT_SCORE, innings=innings, team=team)

    return ParsedIntent(intent=AskIntent.UNSUPPORTED, unsupported_reason="off_topic")
