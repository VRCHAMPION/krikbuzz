"""Request and response bodies for /api/auth. Field names are fixed by the organizer contract."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from krikbuzz.app.auth import validation
from krikbuzz.app.auth.service import AuthenticatedUser


class SignupRequest(BaseModel):
    # Unknown fields (including "role" or "isAdmin") are ignored: accounts are always fans.
    model_config = ConfigDict(extra="ignore")

    email: str
    password: str
    name: str

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return validation.normalize_email(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return validation.check_password(value)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return validation.normalize_name(value)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return validation.normalize_login_email(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return validation.check_login_password(value)


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    role: Literal["fan", "admin"]

    @classmethod
    def of(cls, user: AuthenticatedUser) -> UserOut:
        return cls(id=str(user.id), email=user.email, name=user.name, role=user.role)


class AuthResponse(BaseModel):
    token: str
    user: UserOut


class MeResponse(BaseModel):
    user: UserOut
