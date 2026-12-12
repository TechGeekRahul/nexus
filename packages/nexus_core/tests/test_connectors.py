"""Connector documents, resume cursors, and webhook signature checks."""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from nexus_core.connectors import (
    BaseConnector,
    InvalidWebhookSignature,
    SourceDocument,
    SyncedDocument,
    WebhookDelivery,
    content_hash,
    verify_github_signature,
    verify_slack_signature,
)
from nexus_core.connectors.signatures import (
    GITHUB_SIGNATURE_HEADER,
    SLACK_SIGNATURE_HEADER,
    SLACK_SIGNATURE_MAX_AGE_SECONDS,
    SLACK_TIMESTAMP_HEADER,
)
from nexus_core.db.enums import DocumentKind

SECRET = "test-webhook-secret"
WHEN = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _document(**overrides: object) -> SourceDocument:
    values: dict[str, object] = {
        "external_id": "github:issue:1",
        "kind": DocumentKind.ISSUE,
        "title": "Retry budget",
        "body": "Cap retries at three.",
        "created_at": WHEN,
        "updated_at": WHEN,
    }
    values.update(overrides)
    return SourceDocument.model_validate(values)


def _github_header(body: bytes, secret: str = SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _slack_header(body: bytes, timestamp: str, secret: str = SECRET) -> str:
    signed = b"v0:" + timestamp.encode("ascii") + b":" + body
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"v0={digest}"


class MemoryConnector(BaseConnector):
    """Test double that signs webhook bodies the way GitHub does."""

    def __init__(self, documents: Sequence[SourceDocument], secret: str) -> None:
        self._documents = list(documents)
        self._secret = secret

    async def backfill(self) -> AsyncIterator[SyncedDocument]:
        for index, document in enumerate(self._documents, start=1):
            yield SyncedDocument(document=document, cursor=str(index))

    async def incremental(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        start = 0 if cursor is None else int(cursor)
        for index, document in enumerate(self._documents, start=1):
            if index > start:
                yield SyncedDocument(document=document, cursor=str(index))

    def handle_webhook(self, delivery: WebhookDelivery) -> tuple[SourceDocument, ...]:
        if not verify_github_signature(
            delivery.body,
            delivery.headers.get(GITHUB_SIGNATURE_HEADER),
            self._secret,
        ):
            raise InvalidWebhookSignature
        return (SourceDocument.model_validate(json.loads(delivery.body)),)


def test_content_hash_ignores_timestamps_and_acl() -> None:
    original = _document()
    touched = _document(
        updated_at=WHEN + timedelta(hours=1),
        acl_principals=("github:repo:acme/billing",),
        metadata={"reactions": 4},
    )
    edited = _document(body="Cap retries at four.")

    payload = original.model_dump()
    payload["content_hash"] = "0" * 64
    forged = SourceDocument.model_validate(payload)
    assert forged.content_hash == original.content_hash
    assert original.content_hash == touched.content_hash
    assert original.content_hash == content_hash(
        kind=DocumentKind.ISSUE,
        title="Retry budget",
        body="Cap retries at three.",
    )
    assert edited.content_hash != original.content_hash


def test_content_hash_keeps_unicode_stable() -> None:
    first = content_hash(kind=DocumentKind.SLACK_MESSAGE, title=None, body="ship it — today")
    second = content_hash(kind=DocumentKind.SLACK_MESSAGE, title=None, body="ship it — today")
    assert first == second
    assert len(first) == 64


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _document(created_at=datetime(2026, 3, 1, 12, 0))


def test_base_connector_cannot_be_constructed() -> None:
    with pytest.raises(TypeError):
        BaseConnector()  # type: ignore[abstract]


async def test_backfill_and_incremental_resume_from_the_cursor() -> None:
    connector = MemoryConnector([_document(), _document(external_id="github:issue:2")], SECRET)
    backfill = [item async for item in connector.backfill()]
    assert [item.cursor for item in backfill] == ["1", "2"]
    resumed = [item async for item in connector.incremental(backfill[0].cursor)]
    assert [item.document.external_id for item in resumed] == ["github:issue:2"]
    assert [item async for item in connector.incremental(None)] == backfill


def test_webhook_headers_are_matched_without_case() -> None:
    body = b"{}"
    delivery = WebhookDelivery(body=body, headers={"X-Hub-Signature-256": _github_header(body)})
    assert delivery.headers[GITHUB_SIGNATURE_HEADER] == _github_header(body)


def test_github_signature_rejects_missing_wrong_and_unsigned_bodies() -> None:
    body = b'{"external_id":"github:issue:1"}'
    assert verify_github_signature(body, _github_header(body), SECRET) is True
    assert verify_github_signature(body, None, SECRET) is False
    assert verify_github_signature(body, _github_header(body, secret="other"), SECRET) is False
    assert verify_github_signature(body, _github_header(b"tampered"), SECRET) is False
    assert verify_github_signature(body, _github_header(body), "") is False
    assert verify_github_signature(body, "sha256=not-hex", SECRET) is False
    assert verify_github_signature(body, "signature-\u00e9", SECRET) is False


def test_slack_signature_honours_the_five_minute_window() -> None:
    body = b'{"type":"event_callback"}'
    current = str(int(WHEN.timestamp()))
    stale = str(int(WHEN.timestamp()) - SLACK_SIGNATURE_MAX_AGE_SECONDS - 1)
    edge = str(int(WHEN.timestamp()) - SLACK_SIGNATURE_MAX_AGE_SECONDS)
    assert (
        verify_slack_signature(body, current, _slack_header(body, current), SECRET, now=WHEN)
        is True
    )
    assert verify_slack_signature(body, edge, _slack_header(body, edge), SECRET, now=WHEN) is True
    assert (
        verify_slack_signature(body, stale, _slack_header(body, stale), SECRET, now=WHEN) is False
    )
    assert verify_slack_signature(body, current, None, SECRET, now=WHEN) is False
    assert (
        verify_slack_signature(body, "yesterday", _slack_header(body, current), SECRET, now=WHEN)
        is False
    )
    assert (
        verify_slack_signature(body, current, _slack_header(body, current), "", now=WHEN) is False
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        verify_slack_signature(
            body,
            current,
            _slack_header(body, current),
            SECRET,
            now=WHEN.replace(tzinfo=None),
        )


def test_handle_webhook_rejects_an_unsigned_body_before_parsing() -> None:
    connector = MemoryConnector([], SECRET)
    delivery = WebhookDelivery(body=b"this is not json", headers={})
    with pytest.raises(InvalidWebhookSignature):
        connector.handle_webhook(delivery)


def test_handle_webhook_returns_the_document_after_a_valid_signature() -> None:
    document = _document()
    body = document.model_dump_json(exclude={"content_hash"}).encode()
    connector = MemoryConnector([], SECRET)
    delivery = WebhookDelivery(
        body=body,
        headers={SLACK_SIGNATURE_HEADER: "ignored", GITHUB_SIGNATURE_HEADER: _github_header(body)},
    )
    assert connector.handle_webhook(delivery) == (document,)


def test_delivery_headers_keep_the_slack_name_available() -> None:
    delivery = WebhookDelivery(body=b"{}", headers={SLACK_TIMESTAMP_HEADER: "1"})
    assert SLACK_TIMESTAMP_HEADER in delivery.headers
