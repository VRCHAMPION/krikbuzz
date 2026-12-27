"""Deterministic grounded summaries (en/hi/hinglish) and strict AI summary validation."""

import re
from typing import Any

from krikbuzz.domain.intelligence.models import Language, SummaryFactsBundle

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_HTML_RE = re.compile(r"<[^>]+>|https?://|www\.", re.IGNORECASE)

_FORBIDDEN_CLAIMS = (
    "weather",
    "rain",
    "drizzle",
    "humidity",
    "wind",
    "pitch",
    "dew",
    "crowd",
    "fans roar",
    "stadium",
    "electrifying",
    "yorker",
    "bouncer",
    "slower ball",
    "googly",
    "doosra",
    "km/h",
    "kph",
    "mph",
    "nervous",
    "furious",
    "devastated",
    "ecstatic",
    "win probability",
    "guaranteed",
    "captaincy blunder",
    "tactical masterclass",
    "cover drive",
    "pull shot",
    "sweep shot",
)


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return singular if n == 1 else (plural or f"{singular}s")


def render_deterministic_summary(
    bundle: SummaryFactsBundle,
    *,
    language: Language = "en",
) -> dict[str, Any]:
    """Produce a crisp, grammatically accurate grounded summary with 3 highlights (G2)."""
    if bundle.summary_type == "match":
        return _render_match(bundle, language)
    return _render_innings(bundle, language)


def _render_match(bundle: SummaryFactsBundle, language: Language) -> dict[str, Any]:
    s1 = bundle.scores.get("innings1", {})
    s2 = bundle.scores.get("innings2", {})
    t1, t2 = s1.get("team", ""), s2.get("team", "")
    r1, w1, o1 = int(s1.get("runs", 0)), int(s1.get("wickets", 0)), s1.get("overs", "0.0")
    r2, w2, o2 = int(s2.get("runs", 0)), int(s2.get("wickets", 0)), s2.get("overs", "0.0")
    res_type = bundle.result_type
    margin = bundle.margin or 0
    b_rem = bundle.balls_remaining or 0
    winner = bundle.winner or ""

    if not bundle.completed:
        headline = f"{t1} vs {t2} — Match {bundle.cycle} in progress"
        summary = f"{t1} {r1}/{w1} ({o1}); {t2} {r2}/{w2} ({o2})."
    elif res_type == "tie":
        headline = {
            "en": f"Match tied: {t1} and {t2} level on {r1}",
            "hi": f"मैच टाई: {t1} और {t2} {r1} पर बराबर",
            "hinglish": f"Match tied: {t1} aur {t2} {r1} par barabar",
        }[language]
        summary = {
            "en": f"{t1} posted {r1}/{w1} ({o1}) and {t2} matched it with {r2}/{w2} ({o2}).",
            "hi": f"{t1} ने {r1}/{w1} ({o1}) बनाए और {t2} ने {r2}/{w2} ({o2}) बनाकर मैच टाई किया।",
            "hinglish": (
                f"{t1} ne {r1}/{w1} ({o1}) banaye aur "
                f"{t2} ne {r2}/{w2} ({o2}) banakar match tie kiya."
            ),
        }[language]
    elif res_type == "win_by_runs":
        loser = t2 if winner == t1 else t1
        r_u = _plural(margin, "run")
        headline = {
            "en": f"{winner} won by {margin} {r_u}",
            "hi": f"{winner} ने {margin} रन से जीत दर्ज की",
            "hinglish": f"{winner} ne {margin} {r_u} se jeet darj ki",
        }[language]
        summary = {
            "en": (f"{t1} defended {r1}/{w1} ({o1}) by restricting {loser} to {r2}/{w2} ({o2})."),
            "hi": f"{t1} ने {r1}/{w1} ({o1}) का बचाव करते हुए {loser} को {r2}/{w2} ({o2}) पर रोका।",
            "hinglish": (
                f"{t1} ne {r1}/{w1} ({o1}) defend kiya aur {loser} ko {r2}/{w2} ({o2}) par roka."
            ),
        }[language]
    else:
        w_u = _plural(margin, "wicket")
        b_u = _plural(b_rem, "ball")
        headline = {
            "en": f"{winner} won by {margin} {w_u}",
            "hi": f"{winner} ने {margin} विकेट से जीत हासिल की",
            "hinglish": f"{winner} ne {margin} {w_u} se jeet hasil ki",
        }[language]
        summary = {
            "en": (
                f"{winner} chased down {bundle.target} ({r2}/{w2} in {o2}) "
                f"with {b_rem} {b_u} remaining."
            ),
            "hi": (
                f"{winner} ने {b_rem} गेंद बाकी रहते "
                f"{bundle.target} का लक्ष्य हासिल किया ({r2}/{w2}, {o2})।"
            ),
            "hinglish": (
                f"{winner} ne {b_rem} {b_u} baki rehte "
                f"{bundle.target} chase kiya ({r2}/{w2}, {o2})."
            ),
        }[language]

    # Exactly 3 highlights when facts allow (G2 contract).
    highlights = _pick_three_highlights(bundle, language)
    return {
        "headline": headline,
        "summary": summary,
        "highlights": highlights,
        "source": "deterministic",
        "language": language,
    }


_FIRST_INNINGS_FORBIDDEN_RE = re.compile(
    r"\b("
    r"fell\s+(?:just\s+)?(?:\d+\s+|one\s+|two\s+|three\s+)?runs?\s+short|"
    r"falling\s+(?:just\s+)?(?:\d+\s+|one\s+|two\s+|three\s+)?runs?\s+short|"
    r"(?:just\s+)?(?:\d+\s+|one\s+|two\s+|three\s+)?runs?\s+short\s+of|"
    r"short\s+of\s+(?:the\s+)?(?:\d+\s+)?target|"
    r"failed\s+to\s+(?:chase|reach)|could\s+not\s+chase|"
    r"chased\s+down|chasing\s+(?:the\s+)?(?:target|\d+)|in\s+(?:their|the)\s+chase|"
    r"(?:run|runs)\s+(?:required|needed|to\s+win)|"
    r"(?:need|needed|needs|require|required|requires)\s+(?:\d+\s+|one\s+)?(?:more\s+)?runs?|"
    r"won\s+by|lost\s+by|defeated|victory|defeat|winner|"
    r"sealed\s+the\s+(?:match|win|victory)|clinched\s+the\s+(?:match|win|victory)|"
    r"match\s+tied|tied\s+the\s+match"
    r")\b",
    re.IGNORECASE,
)


def localize_result_text(bundle: SummaryFactsBundle, language: Language) -> str | None:
    """Return a deterministic localized match result sentence without calling an LLM."""
    if not bundle.completed or not bundle.result_type:
        return bundle.result_text
    if language == "en":
        return bundle.result_text
    margin = bundle.margin or 0
    b_rem = bundle.balls_remaining or 0
    winner = bundle.winner or ""
    if bundle.result_type == "tie":
        return {
            "hi": "मैच टाई रहा",
            "hinglish": "Match tie raha",
        }[language]
    if bundle.result_type == "win_by_runs":
        r_u = _plural(margin, "run")
        return {
            "hi": f"{winner} ने {margin} रन से जीत दर्ज की",
            "hinglish": f"{winner} ne {margin} {r_u} se jeet darj ki",
        }[language]
    if bundle.result_type == "win_by_wickets":
        w_u = _plural(margin, "wicket")
        b_u = _plural(b_rem, "ball")
        if b_rem > 0:
            return {
                "hi": f"{winner} ने {margin} विकेट से जीत हासिल की ({b_rem} गेंद बाकी)",
                "hinglish": f"{winner} ne {margin} {w_u} se jeet hasil ki ({b_rem} {b_u} baki)",
            }[language]
        return {
            "hi": f"{winner} ने {margin} विकेट से जीत हासिल की",
            "hinglish": f"{winner} ne {margin} {w_u} se jeet hasil ki",
        }[language]
    return bundle.result_text


def _render_innings(bundle: SummaryFactsBundle, language: Language) -> dict[str, Any]:
    sc = bundle.scores
    team = bundle.batting_team
    runs, wkts, overs = int(sc.get("runs", 0)), int(sc.get("wickets", 0)), sc.get("overs", "0.0")
    target = bundle.target
    if bundle.innings == 1:
        if bundle.completed:
            headline = {
                "en": f"{team} posted {runs}/{wkts} ({overs})",
                "hi": f"{team} ने {runs}/{wkts} ({overs}) बनाए",
                "hinglish": f"{team} ne {runs}/{wkts} ({overs}) banaye",
            }[language]
            summary = {
                "en": f"{team} set a target of {target} runs after {overs} overs.",
                "hi": f"{team} ने {overs} ओवर में {target} रन का लक्ष्य रखा।",
                "hinglish": f"{team} ne {overs} overs mein {target} runs ka target diya.",
            }[language]
        else:
            headline = {
                "en": f"{team} {runs}/{wkts} ({overs}) — Innings 1 recap",
                "hi": f"{team} {runs}/{wkts} ({overs}) — पहली पारी",
                "hinglish": f"{team} {runs}/{wkts} ({overs}) — 1st innings recap",
            }[language]
            summary = {
                "en": f"Live snapshot after {overs} overs: {team} are {runs}/{wkts}.",
                "hi": f"{overs} ओवर के बाद ताज़ा स्थिति: {team} {runs}/{wkts}।",
                "hinglish": f"{overs} overs ke baad live recap: {team} {runs}/{wkts}.",
            }[language]
    else:
        if bundle.completed and bundle.result_text:
            headline = localize_result_text(bundle, language) or bundle.result_text
            summary = {
                "en": f"{team} finished on {runs}/{wkts} ({overs}) chasing {target}.",
                "hi": (
                    f"{target} के लक्ष्य का पीछा करते हुए {team} ने {overs} ओवर में {runs}/{wkts} बनाए।"
                ),
                "hinglish": (
                    f"{target} chase karte hue {team} ne {overs} overs mein {runs}/{wkts} banaye."
                ),
            }[language]
        else:
            headline = {
                "en": f"{team} {runs}/{wkts} ({overs}) chasing {target}",
                "hi": f"{team} {runs}/{wkts} ({overs}) — लक्ष्य {target}",
                "hinglish": f"{team} {runs}/{wkts} ({overs}) — target {target}",
            }[language]
            summary = {
                "en": f"Live chase snapshot after {overs} overs: {team} are {runs}/{wkts}.",
                "hi": f"{overs} ओवर के बाद ताज़ा पीछा: {team} {runs}/{wkts}।",
                "hinglish": f"{overs} overs ke baad live chase: {team} {runs}/{wkts}.",
            }[language]

    highlights = _pick_three_highlights(bundle, language)
    return {
        "headline": headline,
        "summary": summary,
        "highlights": highlights,
        "source": "deterministic",
        "language": language,
    }


def _pick_three_highlights(bundle: SummaryFactsBundle, language: Language) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for fact in bundle.facts:
        if len(items) >= 3:
            break
        txt = _localize_fact_text(fact.fact_key, fact.text, bundle, language)
        items.append({"factKey": fact.fact_key, "text": txt})
    while len(items) < 3 and bundle.facts:
        idx = len(items)
        items.append({"factKey": f"summary_{idx}", "text": bundle.facts[0].text})
    return items[:3]


def _localize_fact_text(
    fact_key: str, default_text: str, bundle: SummaryFactsBundle, language: Language
) -> str:
    if language == "en":
        return default_text
    if fact_key == "result" and bundle.summary_type == "match":
        s1 = bundle.scores.get("innings1", {})
        s2 = bundle.scores.get("innings2", {})
        res_loc = localize_result_text(bundle, language) or ""
        t1, r1, w1, o1 = (
            s1.get("team", ""),
            s1.get("runs", 0),
            s1.get("wickets", 0),
            s1.get("overs", "0.0"),
        )
        t2, r2, w2, o2 = (
            s2.get("team", ""),
            s2.get("runs", 0),
            s2.get("wickets", 0),
            s2.get("overs", "0.0"),
        )
        if language == "hi":
            return f"{res_loc}। {t1} {r1}/{w1} ({o1}), {t2} {r2}/{w2} ({o2})।"
        return f"{res_loc}. {t1} {r1}/{w1} ({o1}), {t2} {r2}/{w2} ({o2})."
    if fact_key == "innings_score" and bundle.summary_type == "innings":
        sc = bundle.scores
        team = bundle.batting_team
        runs, wkts, overs = sc.get("runs", 0), sc.get("wickets", 0), sc.get("overs", "0.0")
        if bundle.innings == 1:
            if bundle.completed and bundle.target is not None:
                return (
                    f"{team} ने {overs} ओवर में {runs}/{wkts} बनाए (लक्ष्य {bundle.target})।"
                    if language == "hi"
                    else (
                        f"{team} ne {overs} overs mein {runs}/{wkts} banaye "
                        f"(target {bundle.target})."
                    )
                )
            return (
                f"{team} {overs} ओवर के बाद {runs}/{wkts} पर।"
                if language == "hi"
                else f"{team} {overs} overs ke baad {runs}/{wkts} par."
            )
        if bundle.completed and bundle.result_text:
            return localize_result_text(bundle, language) or default_text
        return (
            f"{team} {bundle.target} के लक्ष्य पर {overs} ओवर में {runs}/{wkts}।"
            if language == "hi"
            else f"{team} {bundle.target} chase karte hue {overs} overs mein {runs}/{wkts}."
        )
    if fact_key == "top_batter" and bundle.top_batter:
        tb = bundle.top_batter
        if language == "hi":
            return (
                f"{tb['name']} ने {tb['balls']} गेंदों में {tb['runs']} रन बनाए "
                f"({tb['fours']} चौके, {tb['sixes']} छक्के)।"
            )
        return (
            f"{tb['name']} ne {tb['balls']} balls mein {tb['runs']} runs banaye "
            f"({tb['fours']} fours, {tb['sixes']} sixes)."
        )
    if fact_key == "top_bowler" and bundle.top_bowler:
        tw = bundle.top_bowler
        if language == "hi":
            return (
                f"{tw['name']} ने {tw['overs']} ओवर में {tw['runs']} रन देकर {tw['wickets']} विकेट लिए।"
            )
        return (
            f"{tw['name']} ne {tw['overs']} overs mein "
            f"{tw['runs']} runs dekar {tw['wickets']} wickets liye."
        )
    if fact_key == "big_over" and bundle.most_productive_over:
        ov = bundle.most_productive_over
        if language == "hi":
            return f"ओवर {ov['over']} में {ov['runs']} रन बने।"
        return f"Over {ov['over']} mein {ov['runs']} runs bane."
    return default_text


def validate_summary_output(
    data: Any,
    bundle: SummaryFactsBundle,
    *,
    require_three_highlights: bool = True,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Rigorously validate an LLM-generated summary JSON object against `bundle`.

    Returns `(ok, validated_dict_or_none, rejection_reason)`.
    """
    if not isinstance(data, dict):
        return False, None, "not_object"
    headline = data.get("headline")
    summary = data.get("summary")
    highlights = data.get("highlights")
    if not isinstance(headline, str) or not headline.strip():
        return False, None, "missing_headline"
    if not isinstance(summary, str) or not summary.strip():
        return False, None, "missing_summary"
    if len(headline) > 160 or len(summary) > 480:
        return False, None, "too_long"
    if not isinstance(highlights, list):
        return False, None, "missing_highlights"
    if require_three_highlights and len(highlights) != 3:
        return False, None, "wrong_highlight_count"

    valid_keys = {f.fact_key for f in bundle.facts}
    seen_keys: set[str] = set()
    cleaned_hl: list[dict[str, str]] = []
    texts_to_check = [headline.strip(), summary.strip()]

    for item in highlights:
        if not isinstance(item, dict):
            return False, None, "bad_highlight_item"
        fk = item.get("factKey")
        txt = item.get("text")
        if not isinstance(fk, str) or fk not in valid_keys:
            return False, None, "unknown_fact_key"
        if fk in seen_keys:
            return False, None, "duplicate_fact_key"
        if not isinstance(txt, str) or not txt.strip() or len(txt) > 220:
            return False, None, "bad_highlight_text"
        seen_keys.add(fk)
        cleaned_hl.append({"factKey": fk, "text": txt.strip()})
        texts_to_check.append(txt.strip())

    # Validate cycle reference if model included one.
    if "cycle" in data and data["cycle"] != bundle.cycle:
        return False, None, "wrong_cycle"

    joined = " ".join(texts_to_check)
    low = joined.lower()

    if _HTML_RE.search(joined):
        return False, None, "unsafe_markup_or_url"
    for bad in _FORBIDDEN_CLAIMS:
        if bad in low:
            return False, None, f"forbidden_claim:{bad}"

    # Check milestone claims against authoritative facts.
    for term in ("century", "hundred", "half-century", "fifty", "hat-trick", "five-for", "fifer"):
        if re.search(rf"\b{re.escape(term)}\b", low) and term not in bundle.allowed_milestones:
            return False, None, f"unsupported_milestone:{term}"

    # Innings-1 target-setting guard: never allow premature chase/shortfall/result phrasing.
    if (
        bundle.summary_type == "innings"
        and bundle.innings == 1
        and _FIRST_INNINGS_FORBIDDEN_RE.search(joined)
    ):
        return False, None, "first_innings_chase_hallucination"

    # Innings-2 chase & result consistency guard.
    if bundle.summary_type == "innings" and bundle.innings == 2:
        if not bundle.completed:
            if re.search(r"\bwon by\b|\bdefeated\b|\bmatch tied\b|\bchased down\b", low):
                return False, None, "premature_result"
        elif bundle.result_type == "tie":
            if re.search(
                r"\bwon by\b|\bdefeated\b|\blost by\b|\bfell\b.*\bshort\b|\bfalling\b.*\bshort\b",
                low,
            ):
                return False, None, "wrong_winner_tie"
        elif bundle.result_type == "win_by_wickets":
            if re.search(r"\bfell\b.*\bshort\b|\bfalling\b.*\bshort\b|\bfailed to chase\b", low):
                return False, None, "wrong_chase_outcome"
        elif bundle.result_type == "win_by_runs" and re.search(r"\bchased down\b", low):
            return False, None, "wrong_chase_outcome"
        if bundle.completed and bundle.winner:
            other_team = next((t for t in bundle.team_names if t != bundle.winner), None)
            if other_team and re.search(
                rf"{re.escape(other_team.lower())}\s+(?:won|defeated|chased down)", low
            ):
                return False, None, "wrong_winner"
            if bundle.margin is not None:
                m_match = re.search(r"\bwon by\s+(\d+)\b", low)
                if m_match and int(m_match.group(1)) != bundle.margin:
                    return False, None, "wrong_margin"

    # Winner & tie consistency check for completed matches.
    if bundle.summary_type == "match" and bundle.completed:
        if bundle.result_type == "tie":
            if re.search(r"\bwon by\b|\bdefeated\b", low):
                return False, None, "wrong_winner_tie"
        elif bundle.winner:
            other_team = next((t for t in bundle.team_names if t != bundle.winner), None)
            if other_team:
                other_low = other_team.lower()
                if re.search(rf"{re.escape(other_low)}\s+(?:won|defeated|chased down)", low):
                    return False, None, "wrong_winner"
                winner_low = bundle.winner.lower()
                if not re.search(rf"{re.escape(winner_low)}", low):
                    return False, None, "missing_winner"
            if bundle.margin is not None and re.search(r"\bwon by\s+(\d+)\b", low):
                m_match = re.search(r"\bwon by\s+(\d+)\b", low)
                if m_match and int(m_match.group(1)) != bundle.margin:
                    return False, None, "wrong_margin"

    # Reject unknown numbers anywhere in the generated text.
    for raw_num in _NUMBER_RE.findall(joined):
        if raw_num not in bundle.allowed_numbers:
            return False, None, f"unauthorized_number:{raw_num}"

    # Reject mentions of unknown team or player surnames not present in this match.
    allowed_names = {n.lower() for n in (*bundle.team_names, *bundle.player_names)}
    allowed_tokens = {tok for n in allowed_names for tok in n.split()}
    # Check capitalized multi-word names matching "<First> <Last>" patterns.
    for m_name in re.finditer(r"\b([A-Z][a-z]{2,})\s+([A-Z][a-z]{2,})\b", joined):
        full = f"{m_name.group(1)} {m_name.group(2)}".lower()
        t1_tok, t2_tok = m_name.group(1).lower(), m_name.group(2).lower()
        if full in allowed_names:
            continue
        # Ignore common headers like "Match Complete", "End Over", "Top Batter", "Innings One".
        if t1_tok in {
            "match",
            "innings",
            "over",
            "overs",
            "powerplay",
            "middle",
            "death",
            "top",
            "final",
            "best",
            "first",
            "second",
            "live",
            "target",
            "end",
        }:
            continue
        if t1_tok not in allowed_tokens or t2_tok not in allowed_tokens:
            return False, None, f"unknown_entity:{m_name.group(0)}"

    return (
        True,
        {
            "headline": headline.strip(),
            "summary": summary.strip(),
            "highlights": cleaned_hl,
        },
        None,
    )
