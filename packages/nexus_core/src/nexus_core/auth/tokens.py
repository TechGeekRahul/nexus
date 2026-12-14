"""Signed session cookies. The cookie names the person, not their permissions."""

import hmac
import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256

COOKIE_NAME = "nexus_session"
COOKIE_MAX_AGE = 12 * 60 * 60


def issue_token(person_id: uuid.UUID, secret: str, *, now: datetime | None = None) -> str:
    """Sign a session that expires in twelve hours."""
    if not secret:
        raise ValueError("session secret is not configured")
    moment = _aware(now)
    expires = int((moment + timedelta(seconds=COOKIE_MAX_AGE)).timestamp())
    payload = f"{person_id}.{expires}"
    signature = hmac.new(secret.encode(), payload.encode(), sha256).hexdigest()
    return f"{payload}.{signature}"


def read_token(token: str, secret: str, *, now: datetime | None = None) -> uuid.UUID | None:
    """Return the person id when the signature and expiry are valid."""
    if not secret:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    person, expires, signature = parts
    payload = f"{person}.{expires}"
    expected = hmac.new(secret.encode(), payload.encode(), sha256).hexdigest()
    if len(signature) != len(expected) or not hmac.compare_digest(signature, expected):
        return None
    try:
        person_id = uuid.UUID(person)
        expiry = int(expires)
    except ValueError:
        return None
    if expiry < int(_aware(now).timestamp()):
        return None
    return person_id


def _aware(now: datetime | None) -> datetime:
    moment = datetime.now(UTC) if now is None else now
    if moment.tzinfo is None:
        raise ValueError("session time is invalid")
    return moment
