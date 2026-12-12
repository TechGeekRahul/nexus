"""Slack events, channel history, and thread replies."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from nexus_core.connectors.base import BaseConnector, InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import SourceDocument, SyncedDocument
from nexus_core.connectors.signatures import (
    SLACK_SIGNATURE_HEADER,
    SLACK_TIMESTAMP_HEADER,
    verify_slack_signature,
)
from nexus_core.connectors.slack.http import (
    MAX_ATTEMPTS,
    MAX_INLINE_WAIT_SECONDS,
    SLACK_API_BASE,
    SlackApiError,
    SlackRateLimitError,
    SlackTransport,
    default_jitter,
    rate_limit_wait,
    slack_error,
)
from nexus_core.connectors.slack.mapping import (
    challenge_from_payload,
    document_from_slack_message,
    documents_from_event,
    message_ts,
    newer,
    reply_count,
)

_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})
_PAGE_LIMIT = "200"


@dataclass(frozen=True)
class SlackWebhookResult:
    """A verified Events API delivery: a challenge, documents, or neither."""

    challenge: str | None
    documents: tuple[SourceDocument, ...]
    team_id: str | None


def read_slack_webhook(
    delivery: WebhookDelivery,
    secret: str,
    *,
    now: datetime,
) -> SlackWebhookResult:
    """Verify the signature before parsing, then map the event."""
    timestamp = delivery.headers.get(SLACK_TIMESTAMP_HEADER)
    signature = delivery.headers.get(SLACK_SIGNATURE_HEADER)
    if not verify_slack_signature(delivery.body, timestamp, signature, secret, now=now):
        raise InvalidWebhookSignature
    try:
        decoded: object = json.loads(delivery.body)
    except json.JSONDecodeError:
        raise ValueError("slack webhook body is not json") from None
    if not isinstance(decoded, dict):
        raise ValueError("slack webhook body is not an object")
    payload = {str(key): value for key, value in decoded.items()}
    team = payload.get("team_id")
    team_id = team if isinstance(team, str) and team else None
    challenge = challenge_from_payload(payload)
    if challenge is not None:
        return SlackWebhookResult(challenge=challenge, documents=(), team_id=team_id)
    return SlackWebhookResult(
        challenge=None,
        documents=documents_from_event(payload),
        team_id=team_id,
    )


class SlackConnector(BaseConnector):
    """Read Slack channels and turn verified Events API deliveries into documents.

    History is newest first. The cursor stays on the current page until that
    page is finished, then records the newest ``ts``. The next sync asks for
    messages after that ``ts``. Thread replies are read with the parent and
    are not returned again as their own parent.
    """

    def __init__(
        self,
        *,
        token: str,
        signing_secret: str,
        transport: SlackTransport,
        channels: tuple[str, ...] = (),
        api_base: str = SLACK_API_BASE,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        if not token:
            raise ValueError("slack connector requires a token")
        for channel in channels:
            _require_channel(channel)
        self._token = token
        self._signing_secret = signing_secret
        self._transport = transport
        self._channels = channels
        self._api_base = api_base.rstrip("/")
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep if sleep is None else sleep
        self._now: Callable[[], datetime] = _utc_now if now is None else now
        self._jitter: Callable[[float], float] = default_jitter if jitter is None else jitter

    def backfill(self) -> AsyncIterator[SyncedDocument]:
        return self._all_channels()

    def incremental(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        if cursor is not None:
            raise ValueError("slack incremental sync uses a cursor per channel")
        return self._all_channels()

    def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        prefix = "channel:"
        if not stream.startswith(prefix):
            raise ValueError("unknown slack stream")
        channel = stream.removeprefix(prefix)
        _require_channel(channel)
        return self._history(channel, cursor)

    def handle_webhook(self, delivery: WebhookDelivery) -> tuple[SourceDocument, ...]:
        return read_slack_webhook(delivery, self._signing_secret, now=self._now()).documents

    def challenge(self, delivery: WebhookDelivery) -> str | None:
        """Return the URL-verification challenge after the signature checks out."""
        return read_slack_webhook(delivery, self._signing_secret, now=self._now()).challenge

    async def list_channels(self) -> list[str]:
        """Return configured channel ids, or every channel the token can read."""
        if self._channels:
            return list(self._channels)
        found: list[str] = []
        params: dict[str, str] = {
            "limit": _PAGE_LIMIT,
            "types": "public_channel,private_channel",
            "exclude_archived": "true",
        }
        while True:
            payload = await self._api("conversations.list", params)
            channels = payload.get("channels")
            if not isinstance(channels, list):
                raise ValueError("slack channel list is missing channels")
            for channel in channels:
                if isinstance(channel, dict) and isinstance(channel.get("id"), str):
                    found.append(channel["id"])
            page = _next_cursor(payload)
            if page is None:
                return found
            params = {
                "limit": _PAGE_LIMIT,
                "types": "public_channel,private_channel",
                "exclude_archived": "true",
                "cursor": page,
            }

    async def _all_channels(self) -> AsyncIterator[SyncedDocument]:
        for channel in await self.list_channels():
            async for synced in self._history(channel, None):
                yield synced

    async def _history(self, channel: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        page, oldest, high = _parse_cursor(cursor)
        params: dict[str, str] = {"channel": channel, "limit": _PAGE_LIMIT}
        if page is not None:
            if page:
                params["cursor"] = page
        elif oldest is not None:
            params["oldest"] = oldest
        while True:
            payload = await self._api("conversations.history", params)
            messages = _message_list(payload, "slack history is missing messages")
            for message in messages:
                ts = message_ts(message)
                if ts is not None and _is_ts(ts):
                    high = newer(high, ts)
            next_page = _next_cursor(payload)
            actionable = [message for message in messages if _has_content(message, channel)]
            for index, message in enumerate(actionable):
                batch = await self._message_batch(channel, message)
                if not batch or high is None:
                    continue
                is_last_message = next_page is None and index == len(actionable) - 1
                for batch_index, document in enumerate(batch):
                    finished = is_last_message and batch_index == len(batch) - 1
                    stored = _cursor(high, finished=finished, page=page or "")
                    yield SyncedDocument(document=document, cursor=stored)
            if next_page is None:
                return
            page = next_page
            params = {"channel": channel, "limit": _PAGE_LIMIT, "cursor": next_page}

    async def _message_batch(
        self,
        channel: str,
        message: dict[str, Any],
    ) -> list[SourceDocument]:
        """Return the message, then its replies. The parent is not repeated."""
        documents: list[SourceDocument] = []
        document = document_from_slack_message(message, channel=channel)
        if document is not None:
            documents.append(document)
        ts = message_ts(message)
        if ts is None or reply_count(message) == 0:
            return documents
        params = {"channel": channel, "ts": ts, "limit": _PAGE_LIMIT}
        while True:
            payload = await self._api("conversations.replies", params)
            replies = _message_list(payload, "slack replies are missing messages")
            for reply in replies:
                reply_ts = message_ts(reply)
                if reply_ts is None or reply_ts == ts:
                    continue
                reply_document = document_from_slack_message(reply, channel=channel)
                if reply_document is not None:
                    documents.append(reply_document)
            next_page = _next_cursor(payload)
            if next_page is None:
                return documents
            params = {"channel": channel, "ts": ts, "limit": _PAGE_LIMIT, "cursor": next_page}

    async def _api(self, method: str, params: Mapping[str, str]) -> dict[str, Any]:
        delay = 1.0
        url = f"{self._api_base}/{method}"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._transport.request(url, self._headers(), params)
            headers = {name.lower(): value for name, value in response.headers.items()}
            try:
                decoded: object = json.loads(response.body)
            except json.JSONDecodeError:
                decoded = None
            wait = rate_limit_wait(response.status_code, headers, decoded)
            if wait is not None:
                if wait >= MAX_INLINE_WAIT_SECONDS or attempt == MAX_ATTEMPTS:
                    raise SlackRateLimitError(wait)
                await self._sleep(wait)
                continue
            if response.status_code in _TRANSIENT_STATUS:
                if attempt == MAX_ATTEMPTS:
                    raise SlackApiError(str(response.status_code))
                await self._sleep(self._jitter(delay))
                delay *= 2
                continue
            if response.status_code != 200:
                raise SlackApiError(str(response.status_code))
            if not isinstance(decoded, dict):
                raise ValueError("slack response is not json")
            error = slack_error(decoded)
            if error == "ratelimited":
                raise SlackRateLimitError(MAX_INLINE_WAIT_SECONDS)
            if error is not None:
                raise SlackApiError(error)
            return decoded
        raise SlackApiError("0")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", "User-Agent": "nexus"}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _require_channel(channel: str) -> None:
    if not channel.isascii() or not channel.isalnum() or len(channel) > 32:
        raise ValueError("slack channel id is invalid")


def _message_list(payload: dict[str, Any], message: str) -> list[dict[str, Any]]:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise ValueError(message)
    return [item for item in messages if isinstance(item, dict)]


def _next_cursor(payload: dict[str, Any]) -> str | None:
    metadata = payload.get("response_metadata")
    if not isinstance(metadata, dict):
        return None
    cursor = metadata.get("next_cursor")
    if not isinstance(cursor, str) or not cursor:
        return None
    if not cursor.isascii() or len(cursor) > 512:
        raise ValueError("slack page cursor is invalid")
    return cursor


def _parse_cursor(cursor: str | None) -> tuple[str | None, str | None, str | None]:
    """Return the Slack page cursor, the ``oldest`` bound, and the high-water ts."""
    if cursor is None:
        return None, None, None
    try:
        decoded: object = json.loads(cursor)
    except json.JSONDecodeError:
        raise ValueError("slack cursor is not a timestamp") from None
    if not isinstance(decoded, dict):
        raise ValueError("slack cursor is not a timestamp")
    raw_ts = decoded.get("ts")
    if not isinstance(raw_ts, str) or not _is_ts(raw_ts):
        raise ValueError("slack cursor is not a timestamp")
    if decoded.get("mode") == "pending":
        raw_page = decoded.get("cursor")
        if not isinstance(raw_page, str) or not _valid_page_cursor(raw_page):
            raise ValueError("slack cursor is not a timestamp")
        return raw_page, None, raw_ts
    if decoded.get("mode") == "time":
        return None, raw_ts, raw_ts
    raise ValueError("slack cursor is not a timestamp")


def _cursor(high: str | None, *, finished: bool, page: str) -> str:
    if high is None:
        raise ValueError("slack history has no timestamp")
    if finished:
        payload: dict[str, str] = {"mode": "time", "ts": high}
    else:
        payload = {"cursor": page, "mode": "pending", "ts": high}
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _is_ts(value: str) -> bool:
    whole, separator, fraction = value.partition(".")
    if not whole.isascii() or not whole.isdigit():
        return False
    return not separator or (fraction.isascii() and fraction.isdigit())


def _valid_page_cursor(value: str) -> bool:
    return value.isascii() and len(value) <= 512


def _has_content(message: dict[str, Any], channel: str) -> bool:
    if document_from_slack_message(message, channel=channel) is not None:
        return True
    return reply_count(message) > 0
