"""Post one pull-request comment. The caller has already been approved."""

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


async def post_pull_request_comment(
    transport: GithubTransport,
    *,
    token: str,
    owner: str,
    repo: str,
    pull_number: int,
    body: str,
    api_base: str = GITHUB_API_BASE,
) -> None:
    """POST the approved body to the pull request. A bad name never becomes a URL."""
    if not token:
        raise RuntimeError("github token is not configured")
    if not safe_github_repo(owner, repo) or pull_number < 1:
        raise ValueError("github pull request is invalid")
    url = f"{api_base.rstrip('/')}/repos/{owner}/{repo}/issues/{pull_number}/comments"
    response = await transport.request(
        url,
        _headers(token),
        {},
        method="POST",
        content=json.dumps({"body": body}).encode(),
    )
    if response.status_code not in _SUCCESS:
        raise GithubApiError(response.status_code)


class GithubCommentPoster:
    """Open a client only when an approved comment is posted."""

    def __init__(self, token: str, api_base: str = GITHUB_API_BASE) -> None:
        self._token = token
        self._api_base = api_base

    async def post(self, *, owner: str, repo: str, pull_number: int, body: str) -> None:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            await post_pull_request_comment(
                HttpxGithubTransport(client),
                token=self._token,
                owner=owner,
                repo=repo,
                pull_number=pull_number,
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
