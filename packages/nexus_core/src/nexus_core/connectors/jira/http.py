"""Jira HTTP responses, rate-limit waits, and the httpx transport."""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

import httpx

JIRA_API_ROOT = "/rest/api/3"
MAX_ATTEMPTS = 3
MAX_INLINE_WAIT_SECONDS = 60.0


class JiraApiError(Exception):
    """Jira returned a response the connector will not retry."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"jira request failed with status {status_code}")


class JiraRateLimitError(Exception):
    """Jira asked us to wait. The caller decides when to run the sync again."""

    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__("jira rate limit")


@dataclass(frozen=True)
class JiraHttpResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


class JiraTransport(Protocol):
    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> JiraHttpResponse: ...


class HttpxJiraTransport:
    """Send requests through an ``httpx.AsyncClient`` the caller owns and closes.

    Leave redirects disabled on that client. A redirect would otherwise carry
    the Jira credential.
    """

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> JiraHttpResponse:
        response = await self._client.request(
            method,
            url,
            headers=dict(headers),
            content=content,
        )
        lowered = {name.lower(): value for name, value in response.headers.items()}
        return JiraHttpResponse(response.status_code, response.content, lowered)


def default_jitter(delay: float) -> float:
    """Return a delay between half and all of ``delay``."""
    return delay * (0.5 + random.random() / 2)


def rate_limit_wait(status_code: int, headers: Mapping[str, str]) -> float | None:
    """Return how long Jira asked us to wait, or None when the response is not limited."""
    if status_code != 429:
        return None
    retry_after = headers.get("retry-after")
    if retry_after is None:
        return MAX_INLINE_WAIT_SECONDS
    try:
        return max(0.0, float(retry_after))
    except ValueError:
        return MAX_INLINE_WAIT_SECONDS
