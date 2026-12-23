"""Commentary recovery and admin requeue endpoints."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import JSONResponse

from krikbuzz.api.deps import require_admin
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.app.commentary.worker import CommentaryWorker
from krikbuzz.errors import AppError
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.db import live as live_db

router = APIRouter(prefix="/api", tags=["commentary"])

_SEQ_TOKEN = re.compile(r"^[1-9][0-9]{0,17}$")
MAX_RECOVERY_SEQS = 100


@router.get("/matches/{match_id}/commentary")
async def get_commentary_updates(
    match_id: str,
    request: Request,
    seqs: str = Query(..., description="Comma-separated delivery sequences (max 100)"),
) -> JSONResponse:
    """Public bounded lookup so reconnecting clients recover commentary for balls they hold."""
    if match_id != live_db.PUBLIC_ID:
        raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
    tokens = [part.strip() for part in seqs.split(",") if part.strip()]
    if not tokens or len(tokens) > MAX_RECOVERY_SEQS:
        raise AppError(
            f"seqs must contain 1 to {MAX_RECOVERY_SEQS} positive integers",
            code="VALIDATION_ERROR",
            status_code=400,
        )
    parsed: list[int] = []
    for tok in tokens:
        if not _SEQ_TOKEN.match(tok):
            raise AppError(
                "seqs must contain only positive integers",
                code="VALIDATION_ERROR",
                status_code=400,
            )
        parsed.append(int(tok))

    factory = request.app.state.session_factory
    async with factory() as session:
        cmap = await commentary_db.fetch_commentary_map(session, parsed)
    items = [
        {
            "ballSeq": seq,
            "cycle": cycle_no,
            "status": status,
            "commentary": text_val,
        }
        for seq, (status, text_val, cycle_no) in sorted(cmap.items())
    ]
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


@router.post("/matches/{match_id}/commentary/{seq}/requeue")
async def requeue_commentary(
    match_id: str,
    seq: int,
    request: Request,
    _: Annotated[AuthenticatedUser, Depends(require_admin)],
) -> JSONResponse:
    """Administrator-only: requeue a delayed or unavailable commentary job."""
    if match_id != live_db.PUBLIC_ID:
        raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
    if seq < 1:
        raise AppError("seq must be a positive integer", code="VALIDATION_ERROR", status_code=400)

    factory = request.app.state.session_factory
    async with factory() as session, session.begin():
        ok = await commentary_db.requeue_job(session, seq=seq)
    if not ok:
        raise AppError(
            "Commentary job not found or not eligible for requeue",
            code="NOT_FOUND",
            status_code=404,
        )
    worker: CommentaryWorker | None = getattr(request.app.state, "commentary_worker", None)
    if worker is not None:
        worker.wake()
    return JSONResponse({"status": "pending", "ballSeq": seq})
