"""Jira Cloud issues, comments, and signed webhooks."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

from nexus_core.connectors.base import BaseConnector, InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import SourceDocument, SyncedDocument
from nexus_core.connectors.jira.http import (
    JIRA_API_ROOT,
    MAX_ATTEMPTS,
    MAX_INLINE_WAIT_SECONDS,
    JiraApiError,
    JiraHttpResponse,
    JiraRateLimitError,
    JiraTransport,
    default_jitter,
    rate_limit_wait,
)
from nexus_core.connectors.jira.mapping import (
    document_from_comment,
    document_from_issue,
    documents_from_webhook,
)
from nexus_core.connectors.signatures import JIRA_SIGNATURE_HEADER, verify_jira_signature

_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})
JIRA_STREAMS = ("issues", "comments")
_PAGE = 50
_ISSUE_FIELDS = ["summary", "description", "updated", "created", "project", "reporter"]
_KEY_FIELDS = ["updated", "created", "project"]


def read_jira_webhook(delivery: WebhookDelivery, secret: str) -> tuple[SourceDocument, ...]:
    """Verify the signature before parsing, then map the event."""
    signature = delivery.headers.get(JIRA_SIGNATURE_HEADER)
    if not verify_jira_signature(delivery.body, signature, secret):
        raise InvalidWebhookSignature
    try:
        decoded: object = json.loads(delivery.body)
    except json.JSONDecodeError:
        raise ValueError("jira webhook body is not json") from None
    if not isinstance(decoded, dict):
        raise ValueError("jira webhook body is not an object")
    payload = {str(key): value for key, value in decoded.items()}
    return documents_from_webhook(payload)


class JiraConnector(BaseConnector):
    """Read one Jira project and turn signed admin webhooks into documents.

    Search uses ``/rest/api/3/search/jql`` and pages with ``nextPageToken``.
    The cursor is the issue ``updated`` time. The next sync asks for issues
    updated at or after that minute.
    """

    def __init__(
        self,
        *,
        base_url: str,
        email: str,
        api_token: str,
        project: str,
        webhook_secret: str,
        transport: JiraTransport,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        self._base = _require_base(base_url)
        self._email = _require_email(email)
        if not api_token:
            raise ValueError("jira connector requires a token")
        self._token = api_token
        self._project = _require_project(project)
        self._webhook_secret = webhook_secret
        self._transport = transport
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep if sleep is None else sleep
        self._now: Callable[[], datetime] = _utc_now if now is None else now
        self._jitter: Callable[[float], float] = default_jitter if jitter is None else jitter

    def backfill(self) -> AsyncIterator[SyncedDocument]:
        return self._iter_issues(None)

    def incremental(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        return self.iter_stream("issues", cursor)

    def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        since = None if cursor is None else _parse_cursor(cursor)
        if stream == "issues":
            return self._iter_issues(since)
        if stream == "comments":
            return self._iter_comments(since)
        raise ValueError("unknown jira stream")

    def handle_webhook(self, delivery: WebhookDelivery) -> tuple[SourceDocument, ...]:
        principal = f"jira:project:{self._project}"
        documents = read_jira_webhook(delivery, self._webhook_secret)
        return tuple(document for document in documents if principal in document.acl_principals)

    async def _iter_issues(self, since: datetime | None) -> AsyncIterator[SyncedDocument]:
        async for issue in self._search(since, _ISSUE_FIELDS):
            document = document_from_issue(issue)
            yield SyncedDocument(document=document, cursor=_cursor(document.updated_at))

    async def _iter_comments(self, since: datetime | None) -> AsyncIterator[SyncedDocument]:
        async for issue in self._search(since, _KEY_FIELDS):
            if not isinstance(issue, dict):
                raise ValueError("jira issue is invalid")
            key = issue.get("key")
            if not isinstance(key, str):
                raise ValueError("jira issue is invalid")
            ticket = document_from_issue(issue)
            async for comment in self._comment_pages(key):
                document = document_from_comment(comment, issue)
                yield SyncedDocument(document=document, cursor=_cursor(ticket.updated_at))

    async def _search(self, since: datetime | None, fields: list[str]) -> AsyncIterator[object]:
        token: str | None = None
        while True:
            body: dict[str, object] = {
                "jql": _jql(self._project, since),
                "maxResults": _PAGE,
                "fields": fields,
            }
            if token is not None:
                body["nextPageToken"] = token
            payload = await self._post(f"{self._base}{JIRA_API_ROOT}/search/jql", body)
            if not isinstance(payload, dict):
                raise ValueError("jira issue list is invalid")
            issues = payload.get("issues")
            if not isinstance(issues, list):
                raise ValueError("jira issue list is invalid")
            for issue in issues:
                yield issue
            page = payload.get("nextPageToken")
            if not isinstance(page, str) or not page:
                return
            token = page

    async def _comment_pages(self, key: str) -> AsyncIterator[object]:
        start = 0
        while True:
            safe = quote(key, safe="-")
            url = (
                f"{self._base}{JIRA_API_ROOT}/issue/{safe}/comment"
                f"?startAt={start}&maxResults={_PAGE}"
            )
            payload = await self._get(url)
            if not isinstance(payload, dict):
                raise ValueError("jira comment list is invalid")
            comments = payload.get("comments")
            if not isinstance(comments, list):
                raise ValueError("jira comment list is invalid")
            for comment in comments:
                yield comment
            total = payload.get("total")
            start += len(comments)
            if not comments or not isinstance(total, int) or start >= total:
                return

    async def _post(self, url: str, body: Mapping[str, object]) -> object:
        return await self._exchange(url, method="POST", content=json.dumps(body).encode())

    async def _get(self, url: str) -> object:
        return await self._exchange(url)

    async def _exchange(
        self,
        url: str,
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> object:
        delay = 1.0
        headers = self._headers()
        if content is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._transport.request(url, headers, method=method, content=content)
            lowered = {name.lower(): value for name, value in response.headers.items()}
            wait = rate_limit_wait(response.status_code, lowered)
            if wait is not None:
                if wait >= MAX_INLINE_WAIT_SECONDS or attempt == MAX_ATTEMPTS:
                    raise JiraRateLimitError(wait)
                await self._sleep(wait)
                continue
            if response.status_code in _TRANSIENT_STATUS:
                if attempt == MAX_ATTEMPTS:
                    raise JiraApiError(response.status_code)
                await self._sleep(self._jitter(delay))
                delay *= 2
                continue
            if response.status_code != 200:
                raise JiraApiError(response.status_code)
            return _decode(response)
        raise JiraApiError(0)

    def _headers(self) -> dict[str, str]:
        raw = f"{self._email}:{self._token}".encode()
        encoded = base64.b64encode(raw).decode("ascii")
        return {
            "Accept": "application/json",
            "Authorization": f"Basic {encoded}",
            "User-Agent": "nexus",
        }


def _decode(response: JiraHttpResponse) -> object:
    try:
        decoded: object = json.loads(response.body)
    except json.JSONDecodeError:
        raise ValueError("jira response is not json") from None
    return decoded


def _jql(project: str, since: datetime | None) -> str:
    clause = f'project = "{project}"'
    if since is not None:
        stamp = since.astimezone(UTC).strftime("%Y-%m-%d %H:%M")
        clause = f'{clause} AND updated >= "{stamp}"'
    return f"{clause} ORDER BY updated ASC"


def _cursor(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse_cursor(cursor: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(cursor)
    except ValueError:
        raise ValueError("jira cursor is not a timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("jira cursor is not a timestamp")
    return parsed


def _require_base(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query:
        raise ValueError("jira base url is invalid")
    if not parsed.hostname or parsed.path not in {"", "/"}:
        raise ValueError("jira base url is invalid")
    return url.strip().rstrip("/")


def _require_email(email: str) -> str:
    if "@" not in email or ":" in email or not email.strip():
        raise ValueError("jira email is invalid")
    return email.strip()


def _require_project(project: str) -> str:
    if not project.isascii() or not project[:1].isalpha():
        raise ValueError("jira project is invalid")
    if not project.replace("_", "").isalnum() or len(project) > 20:
        raise ValueError("jira project is invalid")
    return project


def _utc_now() -> datetime:
    return datetime.now(UTC)
