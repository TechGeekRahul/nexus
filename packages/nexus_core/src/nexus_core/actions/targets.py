"""Identifiers for a GitHub pull-request comment. They are checked before any request."""

GITHUB_PR_COMMENT = "github_pr_comment"


def safe_github_repo(owner: str, repo: str) -> bool:
    """True when both names can be placed in a GitHub API path."""
    if "/" in owner or "/" in repo:
        return False
    return _token(owner) and _token(repo)


def comment_target(owner: str, repo: str, pull_number: int) -> str:
    """Stable target for one pull request. A second draft reuses the pending row."""
    if not safe_github_repo(owner, repo) or pull_number < 1:
        raise ValueError("github pull request is invalid")
    return f"github:pr:{owner}/{repo}#{pull_number}"


def comment_payload(owner: str, repo: str, pull_number: int, body: str) -> dict[str, object]:
    """The exact comment that approval will post. Callers do not add other fields."""
    return {
        "owner": owner,
        "repo": repo,
        "pull_number": pull_number,
        "body": body,
    }


def _token(value: str) -> bool:
    if not value or not value.isascii():
        return False
    return value.replace(".", "").replace("_", "").replace("-", "").isalnum()
