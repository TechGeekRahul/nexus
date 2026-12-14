"""Identifiers for a GitHub pull-request comment. They are checked before any request."""

GITHUB_PR_COMMENT = "github_pr_comment"
GITHUB_ISSUE = "github_issue"
POSTABLE_ACTIONS = frozenset({GITHUB_PR_COMMENT, GITHUB_ISSUE})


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


def issue_target(owner: str, repo: str, start: str, end: str) -> str:
    """One pending issue for a repository and a window. The query text is not included."""
    if not safe_github_repo(owner, repo):
        raise ValueError("github repository is invalid")
    if not start or not end or any(ord(char) < 32 for char in f"{start}{end}"):
        raise ValueError("window is invalid")
    return f"github:issue:{owner}/{repo}#{start}..{end}"


def issue_payload(owner: str, repo: str, title: str, body: str) -> dict[str, object]:
    """The issue approval will open. The title is fixed by the caller."""
    return {"owner": owner, "repo": repo, "title": title, "body": body}


def _token(value: str) -> bool:
    if not value or not value.isascii():
        return False
    return value.replace(".", "").replace("_", "").replace("-", "").isalnum()
