"""Fan chat HTTP endpoints (organizer contract + public cursor-paginated history)."""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from starlette.responses import JSONResponse

from krikbuzz.api.deps import require_fan_or_admin
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.app.chat.service import ChatRejectedError, ChatService
from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.errors import AppError

router = APIRouter(prefix="/api", tags=["chat"])

_POSITIVE_INT = re.compile(r"^[1-9][0-9]{0,17}$")
_NON_NEGATIVE_INT = re.compile(r"^[0-9]{1,18}$")


def get_chat_service(request: Request) -> ChatService:
    service: ChatService = request.app.state.chat
    return service


def _get_live_optional(request: Request) -> LiveRuntime | None:
    return getattr(request.app.state, "live", None)


class PostChatRequest(BaseModel):
    # Unknown fields (userId, role, status, approvedAt, ...) are ignored.
    model_config = ConfigDict(extra="ignore")

    text: Any = None


def _parse_optional_int(raw: str | None, *, name: str, allow_zero: bool) -> int | None:
    if raw is None or raw == "":
        return None
    pattern = _NON_NEGATIVE_INT if allow_zero else _POSITIVE_INT
    if not pattern.match(raw):
        kind = "non-negative" if allow_zero else "positive"
        raise AppError(f"{name} must be a {kind} integer", code="VALIDATION_ERROR", status_code=400)
    return int(raw)


@router.post("/matches/{match_id}/chat", status_code=201)
async def post_chat_message(
    match_id: str,
    body: PostChatRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)],
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> JSONResponse:
    try:
        message = await service.post_message(
            match_id=match_id,
            user_id=user.id,
            raw_text=body.text,
            runtime=_get_live_optional(request),
        )
    except ChatRejectedError as exc:
        return JSONResponse(
            {"detail": exc.detail, "code": exc.code, "category": exc.category},
            status_code=exc.status_code,
        )
    return JSONResponse({"message": message}, status_code=201)


@router.get("/matches/{match_id}/chat")
async def get_chat_history(
    match_id: str,
    service: Annotated[ChatService, Depends(get_chat_service)],
    before: str | None = None,
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> JSONResponse:
    """Public approved chat history in chronological order, supporting `before` and `after`."""
    before_id = _parse_optional_int(before, name="before", allow_zero=False)
    after_cursor = _parse_optional_int(after, name="after", allow_zero=True)
    data = await service.get_history(
        match_id=match_id,
        limit=limit,
        before_id=before_id,
        after_cursor=after_cursor,
    )
    return JSONResponse(data, headers={"Cache-Control": "no-store"})
