"""Session cookie and the account it names."""

from typing import cast

import structlog
from fastapi import HTTPException, Request, Response

from nexus_api.resources import Resources
from nexus_core.auth import COOKIE_MAX_AGE, COOKIE_NAME, Account, AccountDirectory, read_token
from nexus_core.auth.bootstrap import PostgresDirectory
from nexus_core.config import Settings, get_settings

log = structlog.get_logger()


async def current_account(request: Request) -> Account:
    """Load the signed-in account. Permissions come from the stored row."""
    settings = get_settings()
    token = request.cookies.get(COOKIE_NAME, "")
    secret = settings.session_secret.get_secret_value()
    person_id = read_token(token, secret) if token else None
    if person_id is None:
        raise HTTPException(status_code=401, detail="login required")
    try:
        account = await directory_for(request).get(person_id)
    except HTTPException:
        raise
    except Exception as exc:
        log.info("account_unavailable", error_type=type(exc).__name__)
        raise HTTPException(status_code=503, detail="login is unavailable") from None
    if account is None or not account.principals:
        raise HTTPException(status_code=401, detail="login required")
    return account


def directory_for(request: Request) -> AccountDirectory:
    override = getattr(request.app.state, "accounts", None)
    if override is not None:
        return cast(AccountDirectory, override)
    resources = request.app.state.resources
    if not isinstance(resources, Resources):
        raise HTTPException(status_code=503, detail="login is unavailable")
    return PostgresDirectory(resources.engine)


def require_origin(request: Request) -> None:
    """Reject a browser post from a different site. A missing Origin is allowed."""
    origin = request.headers.get("origin")
    if origin is None:
        return
    allowed = get_settings().web_origin.strip().rstrip("/")
    if origin.strip().rstrip("/") != allowed:
        raise HTTPException(status_code=403, detail="origin is not allowed")


def write_session(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=_secure(settings),
        samesite="lax",
        path="/",
    )


def clear_session(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        secure=_secure(settings),
        samesite="lax",
    )


def actor_name(email: str) -> str:
    cleaned = email.strip()
    if not cleaned or len(cleaned) > 80 or any(ord(char) < 32 for char in cleaned):
        return "unknown"
    return cleaned


def _secure(settings: Settings) -> bool:
    return settings.web_origin.strip().lower().startswith("https://")
