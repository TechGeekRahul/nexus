"""Password hashes. The clear password is not stored or logged."""

import hashlib
import hmac
import secrets

_N = 2**14
_R = 8
_P = 1
_SALT_BYTES = 16
_KEY_BYTES = 32
_DUMMY: str | None = None


def hash_password(password: str) -> str:
    """Return a scrypt hash. The password itself is not part of the result."""
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_KEY_BYTES)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """True when the password matches. A bad record still spends one scrypt."""
    parsed = _parse(stored)
    if parsed is None:
        fallback = _parse(dummy_hash())
        if fallback is None:
            return False
        _derive(password, fallback)
        return False
    derived = _derive(password, parsed)
    return hmac.compare_digest(derived, parsed[4])


def dummy_hash() -> str:
    """A hash used when the email is missing, so the check still takes similar time."""
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password("nexus-dummy-password")
    return _DUMMY


def _derive(password: str, parsed: tuple[int, int, int, bytes, bytes]) -> bytes:
    n, r, p, salt, expected = parsed
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(expected))


def _parse(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return None
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return None
    if (n, r, p) != (_N, _R, _P) or len(salt) != _SALT_BYTES or len(expected) != _KEY_BYTES:
        return None
    return n, r, p, salt, expected
