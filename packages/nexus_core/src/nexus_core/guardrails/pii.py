"""Mask secrets and contact data before text is sent to an external model."""

import re

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?:\+\d[\d().\-\s]{8,}\d|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b)")
_SECRET = re.compile(
    r"\b(?:sk|ghp|github_pat|xox[baprs]|AKIA)[-_A-Za-z0-9]{8,}\b|\bBearer\s+[A-Za-z0-9._\-]+"
)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
_WEBHOOK = re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+")
_USERINFO = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")
_REPLACEMENT = "[redacted]"


def sends_text_externally(model: str) -> bool:
    """Ollama stays on the host. Every other alias is an external provider."""
    return not model.startswith("ollama/")


def redact_text(text: str) -> str:
    """Replace contact data, tokens, private keys, and credential URLs."""
    redacted = _PRIVATE_KEY.sub(_REPLACEMENT, text)
    redacted = _WEBHOOK.sub(_REPLACEMENT, redacted)
    redacted = _USERINFO.sub(_REPLACEMENT, redacted)
    redacted = _EMAIL.sub(_REPLACEMENT, redacted)
    redacted = _SECRET.sub(_REPLACEMENT, redacted)
    return _PHONE.sub(_phone, redacted)


def _phone(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if 10 <= len(digits) <= 15:
        return _REPLACEMENT
    return match.group(0)
