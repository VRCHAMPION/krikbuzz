"""Authentication endpoints (organizer contract): signup, login, and the current user."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from krikbuzz.api.deps import get_auth_service, get_client_ip, require_fan_or_admin
from krikbuzz.api.schemas.auth import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    SignupRequest,
    UserOut,
)
from krikbuzz.app.auth.service import AuthenticatedUser, AuthResult, AuthService

router = APIRouter(prefix="/api/auth", tags=["auth"])

AuthDep = Annotated[AuthService, Depends(get_auth_service)]
IpDep = Annotated[str, Depends(get_client_ip)]


def _response(result: AuthResult, status_code: int) -> JSONResponse:
    body = AuthResponse(token=result.token, user=UserOut.of(result.user))
    # Credentials must never be cached by browsers or intermediaries.
    return JSONResponse(
        body.model_dump(), status_code=status_code, headers={"Cache-Control": "no-store"}
    )


@router.post("/signup", response_model=AuthResponse, status_code=201)
async def signup(body: SignupRequest, auth: AuthDep, ip: IpDep) -> JSONResponse:
    result = await auth.signup(
        email=body.email, password=body.password, name=body.name, client_ip=ip
    )
    return _response(result, 201)


@router.post("/login", response_model=AuthResponse)
async def login(body: LoginRequest, auth: AuthDep, ip: IpDep) -> JSONResponse:
    result = await auth.login(email=body.email, password=body.password, client_ip=ip)
    return _response(result, 200)


@router.get("/me", response_model=MeResponse)
async def me(
    user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)], response: Response
) -> MeResponse:
    response.headers["Cache-Control"] = "no-store"
    return MeResponse(user=UserOut.of(user))
