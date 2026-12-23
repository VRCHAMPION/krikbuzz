"""Exception handlers: every error leaves the API as `{"detail": ..., "code": ...}`.

Validation failures use 400 (not FastAPI's default 422) because 422 is reserved for chat
moderation rejections in the organizer contract.
"""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from krikbuzz.errors import AppError

log = logging.getLogger(__name__)


def _body(detail: str, code: str) -> dict[str, str]:
    return {"detail": detail, "code": code}


async def _app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return JSONResponse(
        _body(exc.detail, exc.code), status_code=exc.status_code, headers=exc.headers
    )


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    phrase = HTTPStatus(exc.status_code).phrase
    code = phrase.upper().replace(" ", "_").replace("'", "")
    return JSONResponse(
        _body(str(exc.detail), code), status_code=exc.status_code, headers=exc.headers
    )


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Name the offending fields only; never echo submitted values (they may be passwords).
    fields = sorted(
        {".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]) for e in exc.errors()}
    )
    return JSONResponse(
        _body(f"Invalid request: {', '.join(fields)}", "VALIDATION_ERROR"), status_code=400
    )


async def _database_unavailable(_: Request, exc: Exception) -> JSONResponse:
    log.warning("database_unavailable", extra={"error_type": type(exc).__name__})
    return JSONResponse(
        _body("The service is temporarily unavailable", "SERVICE_UNAVAILABLE"),
        status_code=503,
        headers={"Retry-After": "5"},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(OperationalError, _database_unavailable)
    app.add_exception_handler(InterfaceError, _database_unavailable)
