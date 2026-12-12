"""GitHub connector: issue listing and webhook deliveries."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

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
from nexus_core.connectors.github.mapping import (
    document_from_commit_row,
    document_from_discussion_node,
    document_from_issue_comment_row,
    document_from_issue_row,
    document_from_pull_row,
    document_from_review_comment_row,
    document_from_review_row,
    map_webhook,
)
from nexus_core.connectors.signatures import GITHUB_SIGNATURE_HEADER, verify_github_signature

_TRANSIENT_STATUS = frozenset({500, 502, 503, 504})
GITHUB_STREAMS = (
    "issues",
    "issue_comments",
    "pulls",
    "review_comments",
    "commits",
    "discussions",
)
_DISCUSSIONS_QUERY = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    discussions(first: 50, after: $after, orderBy: {field: UPDATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        databaseId
        number
        title
        body
        url
        createdAt
        updatedAt
        author { login ... on User { databaseId } }
      }
    }
  }
}
"""


class GithubConnector(BaseConnector):
    """Read a repository and turn verified GitHub webhooks into documents.

    ``backfill`` and ``incremental`` list issues. ``iter_stream`` lists every
    stream in ``GITHUB_STREAMS``. Pull reviews are fetched with their pull
    request. The cursor for a timestamp stream is ``updated_at``. The next
    request starts one second earlier because GitHub's ``since`` is exclusive.
    Commit pages arrive newest first, so a commit cursor stays on the current
    page until that page is finished.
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
        if not token:
            raise ValueError("github connector requires a token")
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
        return self.iter_stream("issues", cursor)

    def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        """Yield one stream. ``cursor`` is the value stored after the previous document."""
        if stream == "commits":
            return self._iter_commits(cursor)
        if stream == "discussions":
            return self._iter_discussions(cursor)
        since = None if cursor is None else _parse_cursor(cursor) - timedelta(seconds=1)
        if stream == "issues":
            return self._iter_issues(since)
        if stream == "issue_comments":
            return self._iter_comments("issues/comments", since, self._map_issue_comment)
        if stream == "pulls":
            return self._iter_pulls(since)
        if stream == "review_comments":
            return self._iter_comments("pulls/comments", since, self._map_review_comment)
        raise ValueError("unknown github stream")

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

    async def _iter_comments(
        self,
        path: str,
        since: datetime | None,
        mapper: Callable[[object], SourceDocument],
    ) -> AsyncIterator[SyncedDocument]:
        params: dict[str, str] = {"sort": "updated", "direction": "asc", "per_page": "100"}
        if since is not None:
            params["since"] = _format_time(since)
        async for page in self._iter_pages(self._repo_url(path), params):
            for item in page:
                document = mapper(item)
                yield SyncedDocument(document=document, cursor=_format_time(document.updated_at))

    async def _iter_pulls(self, since: datetime | None) -> AsyncIterator[SyncedDocument]:
        params = {"state": "all", "sort": "updated", "direction": "asc", "per_page": "100"}
        async for page in self._iter_pages(self._repo_url("pulls"), params):
            for item in page:
                document = document_from_pull_row(item, repo=self._full_name)
                if since is not None and document.updated_at <= since:
                    continue
                cursor = _format_time(document.updated_at)
                yield SyncedDocument(document=document, cursor=cursor)
                number = document.metadata.get("number")
                if not isinstance(number, int):
                    continue
                async for review in self._iter_pages(self._repo_url(f"pulls/{number}/reviews"), {}):
                    for review_row in review:
                        mapped = document_from_review_row(
                            review_row,
                            repo=self._full_name,
                            pull_number=number,
                        )
                        if mapped is not None:
                            yield SyncedDocument(document=mapped, cursor=cursor)

    async def _iter_commits(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        resume_url, since, high_water = _parse_commit_cursor(cursor)
        if resume_url is not None:
            self._require_api_url(resume_url)
        url: str | None = resume_url or self._repo_url("commits")
        params: dict[str, str] = {} if resume_url else {"per_page": "100"}
        if resume_url is None and since is not None:
            params["since"] = _format_time(since)
        high = high_water
        while url is not None:
            payload, headers = await self._get_json(url, params)
            params = {}
            if not isinstance(payload, list):
                raise ValueError("github commit list is not a list")
            documents = [document_from_commit_row(item, repo=self._full_name) for item in payload]
            for document in documents:
                if high is None or document.updated_at > high:
                    high = document.updated_at
            next_url = next_page_url(headers.get("link"), api_base=self._api_base)
            for index, document in enumerate(documents):
                last = next_url is None and index == len(documents) - 1
                if last and high is not None:
                    stored = _commit_cursor("time", when=high)
                elif high is not None:
                    stored = _commit_cursor("pending", when=high, url=url)
                else:
                    continue
                yield SyncedDocument(document=document, cursor=stored)
            url = next_url

    async def _iter_discussions(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        since = None if cursor is None else _parse_cursor(cursor) - timedelta(seconds=1)
        after: str | None = None
        while True:
            payload = await self._post_json(
                f"{self._api_base}/graphql",
                {
                    "query": _DISCUSSIONS_QUERY,
                    "variables": {"owner": self._owner, "name": self._repo, "after": after},
                },
            )
            nodes, end_cursor, has_next = _discussion_page(payload)
            for node in nodes:
                document = document_from_discussion_node(node, repo=self._full_name)
                if since is not None and document.updated_at <= since:
                    continue
                yield SyncedDocument(
                    document=document,
                    cursor=_format_time(document.updated_at),
                )
            if not has_next or not end_cursor:
                return
            after = end_cursor

    async def _iter_pages(
        self,
        url: str | None,
        params: dict[str, str],
    ) -> AsyncIterator[list[object]]:
        while url is not None:
            payload, headers = await self._get_json(url, params)
            params = {}
            if not isinstance(payload, list):
                raise ValueError("github list is not a list")
            yield payload
            url = next_page_url(headers.get("link"), api_base=self._api_base)

    def _require_api_url(self, url: str) -> None:
        target = urlsplit(url)
        base = urlsplit(self._api_base)
        if target.scheme != base.scheme or target.netloc != base.netloc:
            raise ValueError("github next page is not on the api host")

    def _repo_url(self, path: str) -> str:
        owner = quote(self._owner, safe="")
        repo = quote(self._repo, safe="")
        return f"{self._api_base}/repos/{owner}/{repo}/{path}"

    @property
    def _full_name(self) -> str:
        return f"{self._owner}/{self._repo}"

    def _map_issue_comment(self, item: object) -> SourceDocument:
        return document_from_issue_comment_row(item, repo=self._full_name)

    def _map_review_comment(self, item: object) -> SourceDocument:
        return document_from_review_comment_row(item, repo=self._full_name)

    async def _post_json(self, url: str, body: Mapping[str, Any]) -> object:
        headers = self._headers()
        headers["Content-Type"] = "application/json"
        decoded, _headers = await self._exchange(
            url,
            {},
            method="POST",
            content=json.dumps(body).encode(),
            headers=headers,
        )
        return decoded

    async def _get_json(
        self,
        url: str,
        params: Mapping[str, str],
    ) -> tuple[object, dict[str, str]]:
        return await self._exchange(url, params)

    async def _exchange(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[object, dict[str, str]]:
        delay = 1.0
        request_headers = self._headers() if headers is None else headers
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._transport.request(
                url,
                request_headers,
                params,
                method=method,
                content=content,
            )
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
                raise ValueError("github response is not json") from None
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


def _commit_cursor(mode: str, *, when: datetime, url: str | None = None) -> str:
    payload: dict[str, str] = {"mode": mode, "time": _format_time(when)}
    if url is not None:
        payload["url"] = url
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _parse_commit_cursor(cursor: str | None) -> tuple[str | None, datetime | None, datetime | None]:
    """Return the resume URL, the ``since`` bound, and the high-water time."""
    if cursor is None:
        return None, None, None
    try:
        decoded: object = json.loads(cursor)
    except json.JSONDecodeError:
        when = _parse_cursor(cursor)
        return None, when - timedelta(seconds=1), when
    if not isinstance(decoded, dict):
        raise ValueError("github cursor is not a timestamp")
    raw_time = decoded.get("time")
    if not isinstance(raw_time, str):
        raise ValueError("github cursor is not a timestamp")
    when = _parse_cursor(raw_time)
    if decoded.get("mode") == "pending":
        raw_url = decoded.get("url")
        if not isinstance(raw_url, str) or not raw_url:
            raise ValueError("github cursor is not a timestamp")
        return raw_url, None, when
    return None, when - timedelta(seconds=1), when


def _discussion_page(payload: object) -> tuple[list[object], str | None, bool]:
    if not isinstance(payload, dict) or payload.get("errors"):
        raise ValueError("github graphql request failed")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("github graphql request failed")
    repository = data.get("repository")
    if not isinstance(repository, dict):
        raise ValueError("github graphql request failed")
    discussions = repository.get("discussions")
    if not isinstance(discussions, dict):
        raise ValueError("github graphql request failed")
    nodes = discussions.get("nodes")
    page_info = discussions.get("pageInfo")
    if not isinstance(nodes, list) or not isinstance(page_info, dict):
        raise ValueError("github graphql request failed")
    end_cursor = page_info.get("endCursor")
    if end_cursor is not None and not isinstance(end_cursor, str):
        raise ValueError("github graphql request failed")
    cleaned: list[object] = []
    for node in nodes:
        if isinstance(node, dict):
            cleaned.append(node)
    return cleaned, end_cursor, page_info.get("hasNextPage") is True
