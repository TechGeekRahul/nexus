"""Open one GitHub issue. The caller has already been approved."""

import json
from collections.abc import Mapping

import httpx

from nexus_core.actions.targets import safe_github_repo
from nexus_core.connectors.github.http import (
    GITHUB_API_BASE,
    GITHUB_API_VERSION,
    GithubApiError,
    GithubTransport,
    HttpxGithubTransport,
)

_SUCCESS = frozenset({200, 201})
ISSUE_TITLE = "Incident timeline"


async def post_github_issue(
    transport: GithubTransport,
    *,
    token: str,
    owner: str,
    repo: str,
    title: str,
    body: str,
    api_base: str = GITHUB_API_BASE,
) -> None:
    """POST the approved issue. A bad name never becomes a URL."""
    if not token:
        raise RuntimeError("github token is not configured")
    if not safe_github_repo(owner, repo) or not title:
        raise ValueError("github repository is invalid")
    url = f"{api_base.rstrip('/')}/repos/{owner}/{repo}/issues"
    response = await transport.request(
        url,
        _headers(token),
        {},
        method="POST",
        content=json.dumps({"title": title, "body": body}).encode(),
    )
    if response.status_code not in _SUCCESS:
        raise GithubApiError(response.status_code)


class GithubIssuePoster:
    """Open a client only when an approved issue is created."""

    def __init__(self, token: str, api_base: str = GITHUB_API_BASE) -> None:
        self._token = token
        self._api_base = api_base

    async def post(self, *, owner: str, repo: str, title: str, body: str) -> None:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            await post_github_issue(
                HttpxGithubTransport(client),
                token=self._token,
                owner=owner,
                repo=repo,
                title=title,
                body=body,
                api_base=self._api_base,
            )


def _headers(token: str) -> Mapping[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": "nexus",
    }
