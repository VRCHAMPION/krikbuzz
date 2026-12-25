"""Ask the Match HTTP endpoint (organizer contract: POST /api/matches/{id}/ask)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from starlette.responses import JSONResponse

from krikbuzz.api.deps import get_client_ip, get_optional_user
from krikbuzz.app.ask import AskService, AskUnavailableError
from krikbuzz.app.auth.service import AuthenticatedUser

router = APIRouter(prefix="/api", tags=["ask"])


def get_ask_service(request: Request) -> AskService:
    service: AskService = request.app.state.ask
    return service


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: Any = None


@router.post("/matches/{match_id}/ask")
async def ask_the_match(
    match_id: str,
    body: AskRequest,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    ip: Annotated[str, Depends(get_client_ip)],
    service: Annotated[AskService, Depends(get_ask_service)],
) -> JSONResponse:
    """Answer a natural-language question grounded strictly in stored match data."""
    try:
        payload = await service.ask(
            match_id=match_id,
            raw_question=body.question,
            user_id=user.id if user is not None else None,
            client_ip=ip,
        )
    except AskUnavailableError as exc:
        return JSONResponse(
            {"answer": exc.answer, "detail": exc.answer, "code": "ASK_UNAVAILABLE"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})
