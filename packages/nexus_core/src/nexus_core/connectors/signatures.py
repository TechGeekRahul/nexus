"""Webhook signature checks. A failed check means the body is not data."""

import hashlib
import hmac
from datetime import datetime

GITHUB_SIGNATURE_HEADER = "x-hub-signature-256"
SLACK_SIGNATURE_HEADER = "x-slack-signature"
SLACK_TIMESTAMP_HEADER = "x-slack-request-timestamp"
SLACK_SIGNATURE_MAX_AGE_SECONDS = 5 * 60
JIRA_SIGNATURE_HEADER = "x-hub-signature"


def verify_github_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Return whether ``signature_header`` is GitHub's HMAC of the raw body."""
    if not secret or signature_header is None:
        return False
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return _signatures_match(f"sha256={digest}", signature_header)


def verify_slack_signature(
    body: bytes,
    timestamp: str | None,
    signature_header: str | None,
    secret: str,
    *,
    now: datetime,
) -> bool:
    """Return whether the Slack signature is valid and inside the five-minute window."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if not secret or timestamp is None or signature_header is None:
        return False
    if not timestamp.isascii() or not timestamp.isdigit():
        return False
    age = abs(int(now.timestamp()) - int(timestamp))
    if age > SLACK_SIGNATURE_MAX_AGE_SECONDS:
        return False
    signed = b"v0:" + timestamp.encode("ascii") + b":" + body
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return _signatures_match(f"v0={digest}", signature_header)


def verify_jira_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Return whether ``signature_header`` is Jira's HMAC-SHA256 of the raw body."""
    if not secret or signature_header is None or not signature_header.startswith("sha256="):
        return False
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return _signatures_match(digest, signature_header.removeprefix("sha256="))


def _signatures_match(expected: str, presented: str) -> bool:
    try:
        return hmac.compare_digest(expected, presented)
    except (TypeError, ValueError):
        return False
