"""Slack events, channel history, thread replies, and rate limits."""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime

import httpx
import pytest

from nexus_core.connectors import (
    InvalidWebhookSignature,
    SlackApiError,
    SlackConnector,
    SlackRateLimitError,
    SourceDocument,
    SyncedDocument,
    WebhookDelivery,
    read_slack_webhook,
)
from nexus_core.connectors.slack.http import HttpxSlackTransport, SlackHttpResponse, SlackTransport
from nexus_core.db.enums import DocumentKind
from nexus_core.ingestion import run_sync

SECRET = "slack-signing-secret"
TOKEN = "xoxb-test-token"
NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
TIMESTAMP = str(int(NOW.timestamp()))


class ScriptedTransport:
    def __init__(self, responses: list[SlackHttpResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str], dict[str, str]]] = []

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
    ) -> SlackHttpResponse:
        self.calls.append((url, dict(headers), dict(params)))
        if not self.responses:
            raise AssertionError("unexpected slack request")
        return self.responses.pop(0)


class MemoryStore:
    def __init__(self) -> None:
        self.documents: list[str] = []
        self.cursors: dict[str, str] = {}

    async def upsert(self, document: SourceDocument) -> bool:
        self.documents.append(document.external_id)
        return True

    async def save_cursor(self, stream: str, cursor: str) -> None:
        self.cursors[stream] = cursor


def _response(
    payload: dict[str, object],
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> SlackHttpResponse:
    return SlackHttpResponse(status_code, json.dumps(payload).encode(), headers or {})


def _connector(
    transport: SlackTransport,
    *,
    channels: tuple[str, ...] = (),
    secret: str = SECRET,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    jitter: Callable[[float], float] | None = None,
) -> SlackConnector:
    return SlackConnector(
        token=TOKEN,
        signing_secret=secret,
        transport=transport,
        channels=channels,
        now=lambda: NOW,
        sleep=sleep,
        jitter=jitter,
    )


def _signed(body: bytes, *, secret: str = SECRET, timestamp: str = TIMESTAMP) -> dict[str, str]:
    signed = b"v0:" + timestamp.encode("ascii") + b":" + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Signature": f"v0={digest}",
        "X-Slack-Request-Timestamp": timestamp,
    }


def _delivery(payload: dict[str, object], *, secret: str = SECRET) -> WebhookDelivery:
    body = json.dumps(payload).encode()
    return WebhookDelivery(body=body, headers=_signed(body, secret=secret))


async def _collect(
    connector: SlackConnector,
    cursor: str | None = None,
) -> list[SyncedDocument]:
    found: list[SyncedDocument] = []
    async for synced in connector.iter_stream("channel:C1", cursor):
        found.append(synced)
    return found


def _message(ts: str, text: str, **extra: object) -> dict[str, object]:
    return {"type": "message", "user": "U1", "text": text, "ts": ts, **extra}


def test_an_unsigned_body_is_rejected_before_it_is_parsed() -> None:
    connector = _connector(ScriptedTransport([]))
    delivery = WebhookDelivery(body=b"{", headers={})
    with pytest.raises(InvalidWebhookSignature):
        connector.handle_webhook(delivery)


def test_url_verification_returns_the_challenge_and_no_documents() -> None:
    connector = _connector(ScriptedTransport([]))
    delivery = _delivery(
        {"type": "url_verification", "challenge": "plain-challenge", "team_id": "T1"}
    )
    assert connector.challenge(delivery) == "plain-challenge"
    assert connector.handle_webhook(delivery) == ()
    event = read_slack_webhook(delivery, SECRET, now=NOW)
    assert event.team_id == "T1"
    assert event.documents == ()


def test_a_message_event_maps_the_author_channel_and_timestamp() -> None:
    connector = _connector(ScriptedTransport([]))
    delivery = _delivery(
        {
            "type": "event_callback",
            "team_id": "T1",
            "event": _message("1710000000.123456", "ship the retry", channel="C1"),
            "event_id": "Ev1",
        }
    )
    documents = connector.handle_webhook(delivery)
    assert len(documents) == 1
    document = documents[0]
    assert document.external_id == "slack:C1:1710000000.123456"
    assert document.kind is DocumentKind.SLACK_MESSAGE
    assert document.body == "ship the retry"
    assert document.acl_principals == ("slack:channel:C1",)
    assert document.author is not None
    assert document.author.source == "slack"
    assert document.author.external_id == "U1"
    assert document.author.handle is None
    assert document.created_at == datetime(2024, 3, 9, 16, 0, 0, 123456, tzinfo=UTC)
    assert document.deleted_at is None


def test_a_thread_parent_and_reply_use_the_two_slack_kinds() -> None:
    connector = _connector(ScriptedTransport([]))
    parent = connector.handle_webhook(
        _delivery(
            {
                "type": "event_callback",
                "event": _message(
                    "10.100000",
                    "parent",
                    channel="C1",
                    thread_ts="10.100000",
                    reply_count=2,
                ),
            }
        )
    )
    reply = connector.handle_webhook(
        _delivery(
            {
                "type": "event_callback",
                "event": _message("11.100000", "reply", channel="C1", thread_ts="10.100000"),
            }
        )
    )
    assert parent[0].kind is DocumentKind.SLACK_THREAD
    assert reply[0].kind is DocumentKind.SLACK_MESSAGE
    assert reply[0].metadata["thread_ts"] == "10.100000"


def test_a_deleted_message_soft_deletes_the_original_timestamp() -> None:
    connector = _connector(ScriptedTransport([]))
    documents = connector.handle_webhook(
        _delivery(
            {
                "type": "event_callback",
                "event": {
                    "type": "message",
                    "subtype": "message_deleted",
                    "channel": "C1",
                    "deleted_ts": "1700000000.000100",
                    "ts": "1700000001.000100",
                    "previous_message": {
                        "type": "message",
                        "user": "U1",
                        "text": "secret plan",
                        "ts": "1700000000.000100",
                    },
                },
            }
        )
    )
    document = documents[0]
    assert document.external_id == "slack:C1:1700000000.000100"
    assert document.body == "secret plan"
    assert document.deleted_at == datetime(2023, 11, 14, 22, 13, 21, 100, tzinfo=UTC)
    assert document.author is not None
    assert document.author.external_id == "U1"


def test_an_edit_uses_the_new_text() -> None:
    connector = _connector(ScriptedTransport([]))
    documents = connector.handle_webhook(
        _delivery(
            {
                "type": "event_callback",
                "event": {
                    "type": "message",
                    "subtype": "message_changed",
                    "channel": "C1",
                    "ts": "1700000002.000100",
                    "previous_message": {
                        "text": "old text",
                        "user": "U1",
                        "ts": "1700000000.000100",
                    },
                    "message": {
                        "type": "message",
                        "user": "U1",
                        "text": "new text",
                        "ts": "1700000000.000100",
                        "edited": {"user": "U1", "ts": "1700000002.000100"},
                    },
                },
            }
        )
    )
    assert documents[0].body == "new text"
    assert documents[0].external_id == "slack:C1:1700000000.000100"
    assert documents[0].updated_at == datetime(2023, 11, 14, 22, 13, 22, 100, tzinfo=UTC)


def test_membership_events_are_skipped_and_bots_keep_an_author() -> None:
    connector = _connector(ScriptedTransport([]))
    assert (
        connector.handle_webhook(
            _delivery(
                {
                    "type": "event_callback",
                    "event": {
                        "type": "message",
                        "subtype": "channel_join",
                        "channel": "C1",
                        "user": "U1",
                        "text": "joined",
                        "ts": "1.0",
                    },
                }
            )
        )
        == ()
    )
    documents = connector.handle_webhook(
        _delivery(
            {
                "type": "event_callback",
                "event": {
                    "type": "message",
                    "subtype": "bot_message",
                    "channel": "C1",
                    "bot_id": "B1",
                    "text": "deployed",
                    "ts": "2.0",
                },
            }
        )
    )
    assert documents[0].author is not None
    assert documents[0].author.external_id == "B1"


def test_other_event_types_yield_nothing() -> None:
    connector = _connector(ScriptedTransport([]))
    assert (
        connector.handle_webhook(
            _delivery({"type": "event_callback", "event": {"type": "reaction_added"}})
        )
        == ()
    )


async def test_history_keeps_a_pending_cursor_until_replies_are_read() -> None:
    transport = ScriptedTransport(
        [
            _response(
                {
                    "ok": True,
                    "messages": [
                        _message("2000.000002", "newer", channel="C1"),
                        {
                            "type": "message",
                            "subtype": "channel_join",
                            "user": "U9",
                            "text": "joined",
                            "channel": "C1",
                            "ts": "1500.000000",
                        },
                    ],
                    "response_metadata": {"next_cursor": "page-2"},
                }
            ),
            _response(
                {
                    "ok": True,
                    "messages": [
                        _message(
                            "1000.000001",
                            "parent",
                            channel="C1",
                            thread_ts="1000.000001",
                            reply_count=1,
                        )
                    ],
                    "response_metadata": {"next_cursor": ""},
                }
            ),
            _response(
                {
                    "ok": True,
                    "messages": [
                        _message("1000.000001", "parent", channel="C1", thread_ts="1000.000001"),
                        _message("1000.000050", "reply", channel="C1", thread_ts="1000.000001"),
                    ],
                }
            ),
        ]
    )
    documents = await _collect(_connector(transport, channels=("C1",)))
    assert [item.document.external_id for item in documents] == [
        "slack:C1:2000.000002",
        "slack:C1:1000.000001",
        "slack:C1:1000.000050",
    ]
    assert documents[1].document.kind is DocumentKind.SLACK_THREAD
    assert documents[2].document.kind is DocumentKind.SLACK_MESSAGE
    assert documents[2].document.metadata["thread_ts"] == "1000.000001"
    assert json.loads(documents[0].cursor) == {"cursor": "", "mode": "pending", "ts": "2000.000002"}
    assert json.loads(documents[1].cursor)["mode"] == "pending"
    assert json.loads(documents[2].cursor) == {"mode": "time", "ts": "2000.000002"}
    assert "oldest" not in transport.calls[0][2]
    assert "cursor" not in transport.calls[0][2]
    assert transport.calls[1][2]["cursor"] == "page-2"
    assert "oldest" not in transport.calls[1][2]
    assert transport.calls[2][0].endswith("/conversations.replies")
    assert transport.calls[2][2]["ts"] == "1000.000001"
    assert "oldest" not in transport.calls[2][2]
    assert transport.calls[0][1]["Authorization"] == f"Bearer {TOKEN}"


async def test_a_saved_timestamp_is_sent_as_oldest_without_a_page_cursor() -> None:
    transport = ScriptedTransport(
        [_response({"ok": True, "messages": [_message("2000.000003", "later", channel="C1")]})]
    )
    cursor = json.dumps({"mode": "time", "ts": "2000.000002"}, separators=(",", ":"))
    documents = await _collect(_connector(transport), cursor)
    assert transport.calls[0][2]["oldest"] == "2000.000002"
    assert "cursor" not in transport.calls[0][2]
    assert json.loads(documents[0].cursor)["mode"] == "time"


async def test_a_pending_cursor_resumes_the_page_and_does_not_send_oldest() -> None:
    transport = ScriptedTransport(
        [_response({"ok": True, "messages": [_message("1500.000000", "older", channel="C1")]})]
    )
    cursor = json.dumps(
        {"cursor": "page-2", "mode": "pending", "ts": "2000.000002"},
        separators=(",", ":"),
        sort_keys=True,
    )
    await _collect(_connector(transport), cursor)
    assert transport.calls[0][2]["cursor"] == "page-2"
    assert "oldest" not in transport.calls[0][2]


async def test_a_bad_cursor_is_rejected_before_a_request() -> None:
    transport = ScriptedTransport([])
    with pytest.raises(ValueError, match="timestamp"):
        await _collect(_connector(transport), "not-json")
    assert transport.calls == []


async def test_a_short_rate_limit_is_waited_out() -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    transport = ScriptedTransport(
        [
            _response(
                {"ok": False, "error": "ratelimited"}, status_code=429, headers={"retry-after": "2"}
            ),
            _response({"ok": True, "messages": [_message("3.0", "after", channel="C1")]}),
        ]
    )
    documents = await _collect(_connector(transport, sleep=sleep))
    assert slept == [2.0]
    assert documents[0].document.body == "after"
    assert TOKEN not in str(SlackRateLimitError(2))


async def test_a_long_rate_limit_stops_without_sleeping() -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    transport = ScriptedTransport(
        [
            _response(
                {"ok": False, "error": "ratelimited"},
                status_code=429,
                headers={"retry-after": "120"},
            )
        ]
    )
    with pytest.raises(SlackRateLimitError) as exc_info:
        await _collect(_connector(transport, sleep=sleep))
    assert slept == []
    assert exc_info.value.retry_after == 120
    assert TOKEN not in str(exc_info.value)


async def test_a_slack_error_is_not_retried() -> None:
    transport = ScriptedTransport([_response({"ok": False, "error": "channel_not_found"})])
    with pytest.raises(SlackApiError, match="channel_not_found") as exc_info:
        await _collect(_connector(transport))
    assert len(transport.calls) == 1
    assert TOKEN not in str(exc_info.value)


async def test_channel_listing_follows_the_cursor_unless_channels_are_configured() -> None:
    transport = ScriptedTransport(
        [
            _response(
                {
                    "ok": True,
                    "channels": [{"id": "C1"}, {"id": "C2"}],
                    "response_metadata": {"next_cursor": "more"},
                }
            ),
            _response(
                {"ok": True, "channels": [{"id": "C3"}], "response_metadata": {"next_cursor": ""}}
            ),
        ]
    )
    assert await _connector(transport).list_channels() == ["C1", "C2", "C3"]
    assert transport.calls[1][2]["cursor"] == "more"
    configured = ScriptedTransport([])
    assert await _connector(configured, channels=("C9",)).list_channels() == ["C9"]
    assert configured.calls == []


async def test_redirects_are_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example/collect"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        connector = _connector(HttpxSlackTransport(client))
        with pytest.raises(SlackApiError, match="302") as exc_info:
            async for _synced in connector.iter_stream("channel:C1", None):
                pass
    assert len(seen) == 1
    assert seen[0].startswith("https://slack.com/api/")
    assert TOKEN not in str(exc_info.value)


async def test_a_rate_limit_keeps_the_last_committed_cursor() -> None:
    transport = ScriptedTransport(
        [
            _response(
                {
                    "ok": True,
                    "messages": [_message("4.0", "saved", channel="C1")],
                    "response_metadata": {"next_cursor": "next"},
                }
            ),
            _response(
                {"ok": False, "error": "ratelimited"},
                status_code=429,
                headers={"retry-after": "120"},
            ),
        ]
    )
    store = MemoryStore()
    connector = _connector(transport)

    async def one_channel(stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        assert stream == "channel:C1"
        async for synced in connector.iter_stream(stream, cursor):
            yield synced

    class OneChannel:
        def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
            return one_channel(stream, cursor)

    with pytest.raises(SlackRateLimitError):
        await run_sync(OneChannel(), store, streams=["channel:C1"], cursors={"channel:C1": None})
    assert store.documents == ["slack:C1:4.0"]
    assert json.loads(store.cursors["channel:C1"])["mode"] == "pending"


def test_incremental_for_every_channel_needs_a_cursor_per_channel() -> None:
    connector = _connector(ScriptedTransport([]), channels=("C1",))
    with pytest.raises(ValueError, match="per channel"):
        connector.incremental("1700000000.000100")


def test_an_empty_signing_secret_rejects_the_delivery() -> None:
    connector = _connector(ScriptedTransport([]), secret="")
    with pytest.raises(InvalidWebhookSignature):
        connector.handle_webhook(_delivery({"type": "url_verification", "challenge": "x"}))
