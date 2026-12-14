"""Post the stored GitHub payload. The caller has already approved it."""

from collections.abc import Mapping

from nexus_core.actions.github_comment import GithubCommentPoster
from nexus_core.actions.github_issue import GithubIssuePoster
from nexus_core.actions.settle import HeldAction
from nexus_core.actions.targets import GITHUB_ISSUE, GITHUB_PR_COMMENT, safe_github_repo


class GithubDispatcher:
    """Sends one approved comment or issue. An empty token cannot post."""

    def __init__(self, token: str) -> None:
        self._token = token

    def can_post(self, action: HeldAction) -> bool:
        if not self._token:
            return False
        if action.action_type == GITHUB_PR_COMMENT:
            return comment_fields(action.payload) is not None
        if action.action_type == GITHUB_ISSUE:
            return issue_fields(action.payload) is not None
        return False

    async def post(self, action: HeldAction) -> None:
        if action.action_type == GITHUB_PR_COMMENT:
            parsed = comment_fields(action.payload)
            if parsed is None or not self._token:
                raise ValueError("action cannot be posted")
            owner, repo, pull_number, body = parsed
            await GithubCommentPoster(self._token).post(
                owner=owner,
                repo=repo,
                pull_number=pull_number,
                body=body,
            )
            return
        parsed_issue = issue_fields(action.payload)
        if parsed_issue is None or not self._token:
            raise ValueError("action cannot be posted")
        owner, repo, title, body = parsed_issue
        await GithubIssuePoster(self._token).post(owner=owner, repo=repo, title=title, body=body)


def comment_fields(payload: Mapping[str, object]) -> tuple[str, str, int, str] | None:
    owner = payload.get("owner")
    repo = payload.get("repo")
    pull_number = payload.get("pull_number")
    body = payload.get("body")
    if not isinstance(owner, str) or not isinstance(repo, str) or not isinstance(body, str):
        return None
    if isinstance(pull_number, bool) or not isinstance(pull_number, int) or pull_number < 1:
        return None
    if not body or not safe_github_repo(owner, repo):
        return None
    return owner, repo, pull_number, body


def issue_fields(payload: Mapping[str, object]) -> tuple[str, str, str, str] | None:
    owner = payload.get("owner")
    repo = payload.get("repo")
    title = payload.get("title")
    body = payload.get("body")
    if not isinstance(owner, str) or not isinstance(repo, str):
        return None
    if not isinstance(title, str) or not isinstance(body, str) or not title or not body:
        return None
    if not safe_github_repo(owner, repo):
        return None
    return owner, repo, title, body
