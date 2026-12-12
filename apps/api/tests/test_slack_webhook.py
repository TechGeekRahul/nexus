"""Slack webhook signature check and URL verification."""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from nexus_api.main import create_app
from nexus_api.routes.slack import select_slack_source
from nexus_core.config import get_settings
from nexus_core.db.models import Source

SECRET = "slack-signing-secret"


def _signed(body: bytes, *, secret: str = SECRET) -> dict[str, str]:
    timestamp = str(int(datetime.now(UTC).timestamp()))
    signed = b"v0:" + timestamp.encode("ascii") + b":" + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Signature": f"v0={digest}",
        "X-Slack-Request-Timestamp": timestamp,
    }


def _source(team_id: str | None) -> Source:
    config: dict[str, str] = {}
    if team_id is not None:
        config["team_id"] = team_id
    return Source(org_id=uuid.uuid4(), type="slack", config_json=config, status="active")


def test_url_verification_returns_the_challenge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_SLACK_SIGNING_SECRET", SECRET)
    get_settings.cache_clear()
    body = json.dumps({"type": "url_verification", "challenge": "plain-challenge"}).encode()
    with TestClient(create_app()) as client:
        response = client.post("/webhooks/slack", content=body, headers=_signed(body))
    get_settings.cache_clear()
    assert response.status_code == 200
    assert response.json() == {"challenge": "plain-challenge"}


def test_a_bad_signature_is_rejected_before_the_body_is_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEXUS_SLACK_SIGNING_SECRET", SECRET)
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        response = client.post(
            "/webhooks/slack",
            content=b"{",
            headers={
                "X-Slack-Signature": "v0=nope",
                "X-Slack-Request-Timestamp": str(int(datetime.now(UTC).timestamp())),
            },
        )
    get_settings.cache_clear()
    assert response.status_code == 401
    assert response.content == b""


def test_an_empty_signing_secret_rejects_a_signed_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_SLACK_SIGNING_SECRET", "")
    get_settings.cache_clear()
    body = json.dumps({"type": "url_verification", "challenge": "plain-challenge"}).encode()
    with TestClient(create_app()) as client:
        response = client.post("/webhooks/slack", content=body, headers=_signed(body))
    get_settings.cache_clear()
    assert response.status_code == 401


def test_a_verified_join_event_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_SLACK_SIGNING_SECRET", SECRET)
    get_settings.cache_clear()
    body = json.dumps(
        {
            "type": "event_callback",
            "team_id": "T1",
            "event": {
                "type": "message",
                "subtype": "channel_join",
                "channel": "C1",
                "user": "U1",
                "text": "joined",
                "ts": "1.0",
            },
        }
    ).encode()
    with TestClient(create_app()) as client:
        response = client.post("/webhooks/slack", content=body, headers=_signed(body))
    get_settings.cache_clear()
    assert response.status_code == 200
    assert response.content == b""


def test_a_signed_body_that_is_not_json_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_SLACK_SIGNING_SECRET", SECRET)
    get_settings.cache_clear()
    body = b"not-json"
    with TestClient(create_app()) as client:
        response = client.post("/webhooks/slack", content=body, headers=_signed(body))
    get_settings.cache_clear()
    assert response.status_code == 400
    assert response.content == b""


def test_source_selection_matches_one_team() -> None:
    first = _source("T1")
    second = _source("T2")
    assert select_slack_source([first, second], "T2") is second
    assert select_slack_source([first, first], "T1") is None
    assert select_slack_source([first], "T9") is None
    assert select_slack_source([first], None) is first
    assert select_slack_source([first, second], None) is None
