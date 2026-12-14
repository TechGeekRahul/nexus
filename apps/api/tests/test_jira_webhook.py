"""Jira webhook signature check."""

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from nexus_api.main import create_app
from nexus_core.config import get_settings

SECRET = "jira-webhook-secret"


def _signed(body: bytes, *, secret: str = SECRET) -> dict[str, str]:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature": f"sha256={digest}"}


def test_a_bad_signature_is_rejected_before_the_body_is_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_JIRA_WEBHOOK_SECRET", SECRET)
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        response = client.post(
            "/webhooks/jira",
            content=b"UNIQUEBODY",
            headers={"X-Hub-Signature": "sha256=nope"},
        )
    get_settings.cache_clear()
    assert response.status_code == 401
    assert response.content == b""


def test_an_unknown_event_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_JIRA_WEBHOOK_SECRET", SECRET)
    get_settings.cache_clear()
    body = json.dumps({"webhookEvent": "sprint_started"}).encode()
    with TestClient(create_app()) as client:
        response = client.post("/webhooks/jira", content=body, headers=_signed(body))
    get_settings.cache_clear()
    assert response.status_code == 200
    assert response.content == b""
