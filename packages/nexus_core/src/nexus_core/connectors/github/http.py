"""GitHub HTTP responses, rate-limit waits, and the httpx transport."""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import urlsplit

import httpx

GITHUB_API_BASE = "https://api.github.com"
GITHUB_API_VERSION = "2026-03-10"
MAX_ATTEMPTS = 3
MAX_INLINE_WAIT_SECONDS = 60.0


class GithubApiError(Exception):
    """GitHub returned a response the connector will not retry."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"github request failed with status {status_code}")


class GithubRateLimitError(Exception):
    """GitHub asked us to wait. The caller decides when to run the sync again."""

    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__("github rate limit")


@dataclass(frozen=True)
class GithubHttpResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


class GithubTransport(Protocol):
    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> GithubHttpResponse: ...


class HttpxGithubTransport:
    """Send requests through an ``httpx.AsyncClient`` the caller owns and closes.

    Leave redirects disabled on that client. A redirect to another host would
    otherwise carry the GitHub token.
    """

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> GithubHttpResponse:
        response = await self._client.request(
            method,
            url,
            headers=dict(headers),
            params=dict(params) or None,
            content=content,
        )
        lowered = {name.lower(): value for name, value in response.headers.items()}
        return GithubHttpResponse(response.status_code, response.content, lowered)


def default_jitter(delay: float) -> float:
    """Return a delay between half and all of ``delay``."""
    return delay * (0.5 + random.random() / 2)


def rate_limit_wait(status_code: int, headers: Mapping[str, str], *, now: datetime) -> float | None:
    """Return how long GitHub asked us to wait, or None when the response is not limited."""
    limited = status_code == 429 or (
        status_code == 403 and headers.get("x-ratelimit-remaining") == "0"
    )
    if not limited:
        return None
    retry_after = headers.get("retry-after")
    if retry_after is not None:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            return MAX_INLINE_WAIT_SECONDS
    reset = headers.get("x-ratelimit-reset")
    if reset is not None and reset.isdigit():
        return max(0.0, int(reset) - now.timestamp())
    return MAX_INLINE_WAIT_SECONDS


def next_page_url(link: str | None, *, api_base: str) -> str | None:
    """Return the next page URL when it stays on the configured API host."""
    if link is None:
        return None
    url = _link_rel(link, "next")
    if url is None:
        return None
    page = urlsplit(url)
    base = urlsplit(api_base)
    if page.scheme != base.scheme or page.netloc != base.netloc:
        raise ValueError("github next page is not on the api host")
    return url


def _link_rel(link: str, rel: str) -> str | None:
    for part in link.split(","):
        url_and_rel = part.strip().split(";", 1)
        if len(url_and_rel) != 2:
            continue
        raw_url, raw_rel = url_and_rel
        if f'rel="{rel}"' not in raw_rel and f"rel={rel}" not in raw_rel:
            continue
        url = raw_url.strip()
        if url.startswith("<") and url.endswith(">"):
            return url[1:-1]
    return None
