"""Read-only match intelligence API service with bounded cache (zero billable GET calls)."""

import time
from collections import OrderedDict
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.payload import iso
from krikbuzz.domain.intelligence import (
    SUPPORTED_LANGUAGES,
    Language,
    build_catch_up,
    build_player_insights,
    build_summary_facts,
    compute_chase_intelligence,
    compute_partnerships,
    compute_phases,
    detect_highlights,
    detect_turning_points,
    localize_result_text,
    render_deterministic_summary,
)
from krikbuzz.errors import AppError
from krikbuzz.infra.db import intelligence as intel_db
from krikbuzz.infra.db import live as live_db

_CACHE_MAX = 128
_CACHE_TTL_S = 10.0


def parse_language(raw: str | None) -> Language:
    if raw is None or raw == "":
        return "en"
    norm = raw.strip().lower()
    if norm not in SUPPORTED_LANGUAGES:
        raise AppError(
            "lang must be one of: en, hi, hinglish",
            code="VALIDATION_ERROR",
            status_code=400,
        )
    return norm


def _serialize_stored(s: intel_db.StoredSummary) -> dict[str, Any]:
    return {
        "matchId": live_db.PUBLIC_ID,
        "cycle": s.cycle_no,
        "summaryType": s.summary_type,
        "innings": s.innings,
        "status": s.status,
        "sourceSeq": s.source_seq,
        "headline": s.headline,
        "summary": s.summary_text,
        "highlights": s.highlights or [],
        "source": "ai"
        if s.status == "ready"
        else ("deterministic" if s.status == "fallback" else s.status),
        "provider": s.provider,
        "model": s.model,
        "validationStatus": s.validation_status,
        "createdAt": iso(s.created_at),
        "readyAt": iso(s.ready_at) if s.ready_at else None,
        "scores": s.facts.get("scores", {}),
        "winner": s.facts.get("winner"),
        "resultText": s.facts.get("resultText"),
        "topBatter": s.facts.get("topBatter"),
        "topBowler": s.facts.get("topBowler"),
        "bestPartnership": s.facts.get("bestPartnership"),
        "facts": s.facts.get("facts", []),
    }


class IntelligenceService:
    """Zero-LLM read service backed by PostgreSQL + bounded LRU TTL cache."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions
        self._cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()

    def _cache_get(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires, val = entry
        if time.monotonic() >= expires:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return val

    def _cache_set(self, key: tuple[Any, ...], val: dict[str, Any]) -> None:
        self._cache[key] = (time.monotonic() + _CACHE_TTL_S, val)
        self._cache.move_to_end(key)
        while len(self._cache) > _CACHE_MAX:
            self._cache.popitem(last=False)

    async def get_innings_summary(
        self, *, match_id: str, innings: int, cycle_no: int | None = None, lang: Language = "en"
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        if innings not in (1, 2):
            raise AppError("innings must be 1 or 2", code="VALIDATION_ERROR", status_code=400)

        async with self._sessions() as session:
            loaded = await intel_db.load_cycle_snapshot(session, cycle_no=cycle_no)
            if loaded is None:
                raise AppError("Match cycle not found", code="NOT_FOUND", status_code=404)
            stored = await intel_db.get_summary(
                session, cycle_no=loaded.cycle_no, summary_type="innings", innings=innings
            )

        if stored is not None:
            out = _serialize_stored(stored)
            # Localize deterministically when requested language != 'en' or pending.
            if lang != "en" or stored.status == "pending":
                bundle = build_summary_facts(
                    loaded.state,
                    loaded.balls,
                    summary_type="innings",
                    innings_no=innings,
                    source_seq=loaded.as_of_seq,
                )
                det = render_deterministic_summary(bundle, language=lang)
                if lang != "en":
                    out["headline"] = det["headline"]
                    out["summary"] = det["summary"]
                    out["highlights"] = det["highlights"]
                    out["resultText"] = localize_result_text(bundle, lang)
                    out["source"] = "deterministic"
                    out["language"] = lang
            return {"summary": out}

        if innings > len(loaded.state.innings):
            raise AppError("Innings summary not available yet", code="NOT_FOUND", status_code=404)
        inn = loaded.state.innings[innings - 1]
        if inn.legal_balls == 0 and inn.ended is None:
            raise AppError("Innings summary not available yet", code="NOT_FOUND", status_code=404)

        bundle = build_summary_facts(
            loaded.state,
            loaded.balls,
            summary_type="innings",
            innings_no=innings,
            source_seq=loaded.as_of_seq,
        )
        det = render_deterministic_summary(bundle, language=lang)
        return {
            "summary": {
                "matchId": live_db.PUBLIC_ID,
                "cycle": loaded.cycle_no,
                "summaryType": "innings",
                "innings": innings,
                "status": "live_recap" if inn.ended is None else "fallback",
                "sourceSeq": loaded.as_of_seq,
                "headline": det["headline"],
                "summary": det["summary"],
                "highlights": det["highlights"],
                "source": "deterministic",
                "language": lang,
                "scores": bundle.scores,
                "topBatter": bundle.top_batter,
                "topBowler": bundle.top_bowler,
                "bestPartnership": bundle.best_partnership,
                "facts": [f.to_dict() for f in bundle.facts],
            }
        }

    async def get_match_summary(
        self, *, match_id: str, cycle_no: int | None = None, lang: Language = "en"
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        async with self._sessions() as session:
            loaded = await intel_db.load_cycle_snapshot(session, cycle_no=cycle_no)
            if loaded is None:
                raise AppError("Match cycle not found", code="NOT_FOUND", status_code=404)
            stored_rows = await intel_db.list_cycle_summaries(session, cycle_no=loaded.cycle_no)
            recent_done = await intel_db.list_recent_completed_summaries(session, limit=3)

        cache_key = ("summary", loaded.cycle_no, loaded.as_of_seq, lang, len(stored_rows))
        if (hit := self._cache_get(cache_key)) is not None:
            return hit

        match_row = next((r for r in stored_rows if r.summary_type == "match"), None)
        innings_rows = []
        for r in stored_rows:
            if r.summary_type != "innings":
                continue
            row_out = _serialize_stored(r)
            if lang != "en" and r.innings in (1, 2) and r.innings <= len(loaded.state.innings):
                ib = build_summary_facts(
                    loaded.state,
                    loaded.balls,
                    summary_type="innings",
                    innings_no=r.innings,
                    source_seq=loaded.as_of_seq,
                )
                i_det = render_deterministic_summary(ib, language=lang)
                row_out["headline"] = i_det["headline"]
                row_out["summary"] = i_det["summary"]
                row_out["highlights"] = i_det["highlights"]
                row_out["resultText"] = localize_result_text(ib, lang)
                row_out["source"] = "deterministic"
                row_out["language"] = lang
            innings_rows.append(row_out)

        if match_row is not None and lang == "en" and match_row.status in ("ready", "fallback"):
            active_summary = _serialize_stored(match_row)
            active_summary["language"] = "en"
        elif loaded.status == "completed":
            bundle = build_summary_facts(
                loaded.state,
                loaded.balls,
                summary_type="match",
                innings_no=0,
                source_seq=loaded.as_of_seq,
            )
            det = render_deterministic_summary(bundle, language=lang)
            active_summary = {
                "matchId": live_db.PUBLIC_ID,
                "cycle": loaded.cycle_no,
                "summaryType": "match",
                "innings": 0,
                "status": "pending"
                if (match_row and match_row.status == "pending")
                else "fallback",
                "sourceSeq": loaded.as_of_seq,
                "headline": det["headline"],
                "summary": det["summary"],
                "highlights": det["highlights"],
                "source": "deterministic",
                "language": lang,
                "scores": bundle.scores,
                "winner": bundle.winner,
                "resultText": localize_result_text(bundle, lang),
                "topBatter": bundle.top_batter,
                "topBowler": bundle.top_bowler,
                "bestPartnership": bundle.best_partnership,
                "facts": [f.to_dict() for f in bundle.facts],
            }
        else:
            inn_no = loaded.state.current_innings.number
            bundle = build_summary_facts(
                loaded.state,
                loaded.balls,
                summary_type="innings",
                innings_no=inn_no,
                source_seq=loaded.as_of_seq,
            )
            det = render_deterministic_summary(bundle, language=lang)
            active_summary = {
                "matchId": live_db.PUBLIC_ID,
                "cycle": loaded.cycle_no,
                "summaryType": "live_recap",
                "innings": inn_no,
                "status": "live_recap",
                "sourceSeq": loaded.as_of_seq,
                "headline": det["headline"],
                "summary": det["summary"],
                "highlights": det["highlights"],
                "source": "deterministic",
                "language": lang,
                "scores": bundle.scores,
                "winner": None,
                "resultText": None,
                "topBatter": bundle.top_batter,
                "topBowler": bundle.top_bowler,
                "bestPartnership": bundle.best_partnership,
                "facts": [f.to_dict() for f in bundle.facts],
            }

        res = {
            "matchId": live_db.PUBLIC_ID,
            "cycle": loaded.cycle_no,
            "cycleStatus": loaded.status,
            "asOfSeq": loaded.as_of_seq,
            "summary": active_summary,
            "inningsSummaries": innings_rows,
            "previousResult": loaded.previous_result,
            "recentCompleted": [_serialize_stored(r) for r in recent_done],
        }
        self._cache_set(cache_key, res)
        return res

    async def get_recent_summaries(self, *, match_id: str, limit: int = 10) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        async with self._sessions() as session:
            rows = await intel_db.list_recent_completed_summaries(session, limit=limit)
        return {"summaries": [_serialize_stored(r) for r in rows]}

    async def get_highlights(
        self,
        *,
        match_id: str,
        cycle_no: int | None = None,
        innings: int | None = None,
        kind: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        if innings is not None and innings not in (1, 2):
            raise AppError("innings must be 1 or 2", code="VALIDATION_ERROR", status_code=400)
        cap = max(1, min(limit, 40))
        async with self._sessions() as session:
            loaded = await intel_db.load_cycle_snapshot(session, cycle_no=cycle_no)
            if loaded is None:
                raise AppError("Match cycle not found", code="NOT_FOUND", status_code=404)
        hl = list(detect_highlights(loaded.state, loaded.balls, innings_filter=innings, limit=40))
        if kind and kind != "all":
            hl = [h for h in hl if h.kind == kind]
        tp = detect_turning_points(loaded.state, loaded.balls, innings_filter=innings, limit=5)
        return {
            "matchId": live_db.PUBLIC_ID,
            "cycle": loaded.cycle_no,
            "asOfSeq": loaded.as_of_seq,
            "highlights": [h.to_dict() for h in hl[-cap:]],
            "turningPoints": [t.to_dict() for t in tp],
        }

    async def get_catch_up(
        self,
        *,
        match_id: str,
        since_seq: int | None = None,
        since_cycle: int | None = None,
        overs: int | None = None,
        balls: int | None = None,
        innings_only: bool = False,
        lang: Language = "en",
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        async with self._sessions() as session:
            loaded = await intel_db.load_cycle_snapshot(session, cycle_no=None)
            if loaded is None:
                raise AppError("Match not found", code="NOT_FOUND", status_code=404)
        return build_catch_up(
            loaded.state,
            loaded.balls,
            since_seq=since_seq,
            since_cycle=since_cycle,
            last_overs=overs,
            last_balls=balls,
            current_innings_only=innings_only,
            language=lang,
            previous_result=loaded.previous_result,
        )

    async def get_intelligence(
        self, *, match_id: str, cycle_no: int | None = None, lang: Language = "en"
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        async with self._sessions() as session:
            loaded = await intel_db.load_cycle_snapshot(session, cycle_no=cycle_no)
            if loaded is None:
                raise AppError("Match cycle not found", code="NOT_FOUND", status_code=404)
            stored_rows = await intel_db.list_cycle_summaries(session, cycle_no=loaded.cycle_no)
            recent_done = await intel_db.list_recent_completed_summaries(session, limit=3)

        key = ("intel", loaded.cycle_no, loaded.as_of_seq, lang, len(stored_rows))
        if (hit := self._cache_get(key)) is not None:
            return hit

        inn = loaded.state.current_innings
        bundle = build_summary_facts(
            loaded.state,
            loaded.balls,
            summary_type="match" if loaded.status == "completed" else "innings",
            innings_no=0 if loaded.status == "completed" else inn.number,
            source_seq=loaded.as_of_seq,
        )
        det = render_deterministic_summary(bundle, language=lang)
        stored_match = next((r for r in stored_rows if r.summary_type == "match"), None)
        if (
            stored_match is not None
            and lang == "en"
            and stored_match.status in ("ready", "fallback")
        ):
            recap = _serialize_stored(stored_match)
        else:
            recap = {
                "matchId": live_db.PUBLIC_ID,
                "cycle": loaded.cycle_no,
                "summaryType": bundle.summary_type,
                "innings": bundle.innings,
                "status": "live_recap" if loaded.status != "completed" else "fallback",
                "sourceSeq": loaded.as_of_seq,
                "headline": det["headline"],
                "summary": det["summary"],
                "highlights": det["highlights"],
                "source": "deterministic",
                "language": lang,
            }

        chase = compute_chase_intelligence(loaded.state)
        phases = [p.to_dict() for p in compute_phases(inn, loaded.balls)]
        partnerships = [
            p.to_dict() for p in compute_partnerships(loaded.state, inn.number, loaded.balls)
        ]
        best_part = max(partnerships, key=lambda p: p["runs"], default=None)
        insights = build_player_insights(loaded.state, inn.number)
        highlights = [h.to_dict() for h in detect_highlights(loaded.state, loaded.balls, limit=30)]
        turning = [t.to_dict() for t in detect_turning_points(loaded.state, loaded.balls, limit=5)]

        res = {
            "matchId": live_db.PUBLIC_ID,
            "cycle": loaded.cycle_no,
            "cycleStatus": loaded.status,
            "innings": inn.number,
            "asOfSeq": loaded.as_of_seq,
            "language": lang,
            "recap": recap,
            "chase": chase.to_dict() if chase else None,
            "phases": phases,
            "playerInsights": insights,
            "partnerships": partnerships,
            "bestPartnership": best_part,
            "highlights": highlights[-20:],
            "turningPoints": turning,
            "previousCompleted": _serialize_stored(recent_done[0]) if recent_done else None,
            "recentCompleted": [_serialize_stored(r) for r in recent_done],
        }
        self._cache_set(key, res)
        return res
