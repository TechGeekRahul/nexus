"""GitHub connector: issue listing and webhook deliveries."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from nexus_core.connectors.base import BaseConnector, InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import SourceDocument, SyncedDocument
from nexus_core.connectors.github.http import (
    GITHUB_API_BASE,
    GITHUB_API_VERSION,
    MAX_ATTEMPTS,
    MAX_INLINE_WAIT_SECONDS,
    GithubApiError,
    GithubRateLimitError,
    GithubTransport,
    default_jitter,
    next_page_url,
    rate_limit_wait,
)
from nexus_core.connectors.github.mapping import document_from_issue_row, map_webhook
from nexus_core.connectors.signatures import GITHUB_SIGNATURE_HEADER, verify_github_signature

_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})


class GithubConnector(BaseConnector):
    """List repository issues and turn verified GitHub webhooks into documents.

    The cursor stored after an issue is that issue's ``updated_at``. The next
    listing requests issues updated after one second earlier, because GitHub's
    ``since`` parameter is exclusive and two issues can share a timestamp.
    Pull requests that appear in the issues list are skipped: the id on that
    row is an issue id, not a pull request id.
    """

    def __init__(
        self,
        *,
        owner: str,
        repo: str,
        token: str,
        webhook_secret: str,
        transport: GithubTransport,
        api_base: str = GITHUB_API_BASE,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        if not owner or not repo or "/" in owner or "/" in repo:
            raise ValueError("github owner and repo must be non-empty path segments")
        if not token or not webhook_secret:
            raise ValueError("github connector requires a token and a webhook secret")
        self._owner = owner
        self._repo = repo
        self._token = token
        self._webhook_secret = webhook_secret
        self._transport = transport
        self._api_base = api_base.rstrip("/")
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep if sleep is None else sleep
        self._now: Callable[[], datetime] = _utc_now if now is None else now
        self._jitter: Callable[[float], float] = default_jitter if jitter is None else jitter

    def backfill(self) -> AsyncIterator[SyncedDocument]:
        return self._iter_issues(None)

    def incremental(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        since = None if cursor is None else _parse_cursor(cursor) - timedelta(seconds=1)
        return self._iter_issues(since)

    def handle_webhook(self, delivery: WebhookDelivery) -> tuple[SourceDocument, ...]:
        signature = delivery.headers.get(GITHUB_SIGNATURE_HEADER)
        if not verify_github_signature(delivery.body, signature, self._webhook_secret):
            raise InvalidWebhookSignature
        try:
            decoded: object = json.loads(delivery.body)
        except json.JSONDecodeError:
            raise ValueError("github webhook body is not json") from None
        if not isinstance(decoded, dict):
            raise ValueError("github webhook body is not an object")
        payload: dict[str, Any] = {str(key): value for key, value in decoded.items()}
        event = delivery.headers.get("x-github-event", "")
        return map_webhook(event, payload, repo=f"{self._owner}/{self._repo}")

    async def _iter_issues(self, since: datetime | None) -> AsyncIterator[SyncedDocument]:
        owner = quote(self._owner, safe="")
        repo = quote(self._repo, safe="")
        url: str | None = f"{self._api_base}/repos/{owner}/{repo}/issues"
        params: dict[str, str] = {
            "state": "all",
            "sort": "updated",
            "direction": "asc",
            "per_page": "100",
        }
        if since is not None:
            params["since"] = _format_time(since)
        while url is not None:
            payload, headers = await self._get_json(url, params)
            params = {}
            if not isinstance(payload, list):
                raise ValueError("github issue list is not a list")
            for item in payload:
                document = document_from_issue_row(item, repo=f"{self._owner}/{self._repo}")
                if document is None:
                    continue
                yield SyncedDocument(document=document, cursor=_format_time(document.updated_at))
            url = next_page_url(headers.get("link"), api_base=self._api_base)

    async def _get_json(
        self,
        url: str,
        params: Mapping[str, str],
    ) -> tuple[object, dict[str, str]]:
        delay = 1.0
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._transport.request(url, self._headers(), params)
            headers = {name.lower(): value for name, value in response.headers.items()}
            wait = rate_limit_wait(response.status_code, headers, now=self._now())
            if wait is not None:
                if wait >= MAX_INLINE_WAIT_SECONDS or attempt == MAX_ATTEMPTS:
                    raise GithubRateLimitError(wait)
                await self._sleep(wait)
                continue
            if response.status_code in _TRANSIENT_STATUS:
                if attempt == MAX_ATTEMPTS:
                    raise GithubApiError(response.status_code)
                await self._sleep(self._jitter(delay))
                delay *= 2
                continue
            if response.status_code != 200:
                raise GithubApiError(response.status_code)
            try:
                decoded: object = json.loads(response.body)
            except json.JSONDecodeError:
                raise ValueError("github issue list is not json") from None
            return decoded, headers
        raise GithubApiError(0)

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": "nexus",
        }


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parse_cursor(cursor: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(cursor)
    except ValueError:
        raise ValueError("github cursor is not a timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("github cursor is not a timestamp")
    return parsed


def _format_time(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
