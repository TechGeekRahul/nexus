"""Sign in and sign out. The cookie does not carry permissions."""

import json
from typing import cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from nexus_api.deps import (
    clear_session,
    current_account,
    directory_for,
    require_origin,
    write_session,
)
from nexus_core.auth import Account, issue_token
from nexus_core.config import get_settings

router = APIRouter()
log = structlog.get_logger()
_BODY_LIMIT = 1_000


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str

    @field_validator("email", "password")
    @classmethod
    def _bounded(cls, value: str) -> str:
        if not value or len(value) > 200 or any(ord(char) < 32 for char in value):
            raise ValueError("login is invalid")
        return value


class AccountOut(BaseModel):
    email: str
    display_name: str
    principals: list[str]


@router.post("/auth/login")
async def login(request: Request) -> JSONResponse:
    """Set the session cookie when the email and password match."""
    require_origin(request)
    body = _login_body(await _object(request))
    settings = get_settings()
    try:
        account = await directory_for(request).authenticate(body.email, body.password)
    except HTTPException:
        raise
    except Exception as exc:
        log.info("login_unavailable", error_type=type(exc).__name__)
        raise HTTPException(status_code=503, detail="login is unavailable") from None
    if account is None or not account.principals:
        log.info("login_failed")
        raise HTTPException(status_code=401, detail="login failed")
    try:
        token = issue_token(account.person_id, settings.session_secret.get_secret_value())
    except ValueError:
        raise HTTPException(status_code=503, detail="login is unavailable") from None
    log.info("login_succeeded")
    response = JSONResponse(content=_out(account).model_dump())
    write_session(response, token, settings)
    return response


@router.post("/auth/logout", status_code=204)
async def logout() -> Response:
    response = Response(status_code=204)
    clear_session(response, get_settings())
    return response


@router.get("/auth/me", response_model=AccountOut)
async def me(request: Request) -> AccountOut:
    return _out(await current_account(request))


def _out(account: Account) -> AccountOut:
    return AccountOut(
        email=account.email,
        display_name=account.display_name,
        principals=list(account.principals),
    )


async def _object(request: Request) -> object:
    raw = await request.body()
    if len(raw) > _BODY_LIMIT:
        raise HTTPException(status_code=422, detail="login is invalid")
    try:
        return cast(object, json.loads(raw))
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="login is invalid") from None


def _login_body(payload: object) -> LoginIn:
    try:
        return LoginIn.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="login is invalid") from None
