"""Slack Web API responses and rate-limit waits."""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

import httpx

SLACK_API_BASE = "https://slack.com/api"
MAX_ATTEMPTS = 3
MAX_INLINE_WAIT_SECONDS = 60.0


class SlackApiError(Exception):
    """Slack rejected the request."""

    def __init__(self, error: str) -> None:
        self.error = error
        super().__init__(f"slack request failed: {error}")


class SlackRateLimitError(Exception):
    """Slack asked us to wait. The caller decides when to run the sync again."""

    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__("slack rate limit")


@dataclass(frozen=True)
class SlackHttpResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


class SlackTransport(Protocol):
    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
    ) -> SlackHttpResponse: ...


class HttpxSlackTransport:
    """Send requests through an ``httpx.AsyncClient`` the caller owns and closes."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
    ) -> SlackHttpResponse:
        response = await self._client.get(
            url,
            headers=dict(headers),
            params=dict(params) or None,
        )
        lowered = {name.lower(): value for name, value in response.headers.items()}
        return SlackHttpResponse(response.status_code, response.content, lowered)


def default_jitter(delay: float) -> float:
    return delay * (0.5 + random.random() / 2)


def rate_limit_wait(status_code: int, headers: Mapping[str, str], payload: object) -> float | None:
    """Return how long Slack asked us to wait, or None when the call is not limited."""
    limited = status_code == 429
    if isinstance(payload, dict) and payload.get("error") == "ratelimited":
        limited = True
    if not limited:
        return None
    retry_after = headers.get("retry-after")
    if retry_after is not None:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            return MAX_INLINE_WAIT_SECONDS
    return MAX_INLINE_WAIT_SECONDS


def slack_error(payload: object) -> str | None:
    """Return Slack's error code when the body is a failed Web API response."""
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return None
    error = payload.get("error")
    if (
        isinstance(error, str)
        and error.isascii()
        and error.replace("_", "").isalnum()
        and len(error) <= 64
    ):
        return error
    return "unknown"
