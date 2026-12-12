"""Map GitHub webhook and issue payloads onto source documents."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from nexus_core.connectors.documents import SourceAuthor, SourceDocument
from nexus_core.db.enums import DocumentKind


class GithubUser(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    login: str


class GithubThread(BaseModel):
    """Fields shared by issues and pull requests."""

    model_config = ConfigDict(extra="ignore")

    id: int
    number: int
    title: str | None = None
    body: str | None = None
    html_url: str
    user: GithubUser | None = None
    created_at: datetime
    updated_at: datetime
    state: str | None = None
    pull_request: dict[str, Any] | None = None


class GithubComment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    body: str | None = None
    html_url: str | None = None
    user: GithubUser | None = None
    created_at: datetime
    updated_at: datetime


class GithubReview(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    body: str | None = None
    html_url: str | None = None
    user: GithubUser | None = None
    submitted_at: datetime
    state: str | None = None


class GithubCommitUser(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str | None = None
    email: str | None = None


class GithubCommit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    message: str | None = None
    timestamp: datetime
    url: str | None = None
    author: GithubCommitUser | None = None


class GithubDiscussion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    number: int
    title: str | None = None
    body: str | None = None
    html_url: str
    user: GithubUser | None = None
    created_at: datetime
    updated_at: datetime
    state: str | None = None


class _RepositoryEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: str
    repository: dict[str, Any]


class _IssueEvent(_RepositoryEvent):
    issue: GithubThread


class _IssueCommentEvent(_RepositoryEvent):
    issue: GithubThread
    comment: GithubComment


class _PullRequestEvent(_RepositoryEvent):
    pull_request: GithubThread


class _ReviewEvent(_RepositoryEvent):
    review: GithubReview
    pull_request: GithubThread


class _ReviewCommentEvent(_RepositoryEvent):
    comment: GithubComment
    pull_request: GithubThread


class _PushEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ref: str | None = None
    commits: list[GithubCommit]
    repository: dict[str, Any]


class _DiscussionEvent(_RepositoryEvent):
    discussion: GithubDiscussion


# The schema has no discussion-comment kind. Ping carries no document.
_IGNORED_EVENTS = frozenset({"ping", "discussion_comment"})


def map_webhook(event: str, payload: dict[str, Any], *, repo: str) -> tuple[SourceDocument, ...]:
    """Return documents for one verified delivery. Another repository yields nothing."""
    if event in _IGNORED_EVENTS or event not in _HANDLERS:
        return ()
    full_name = _repository_name(payload)
    if full_name is None or full_name.lower() != repo.lower():
        return ()
    try:
        return _HANDLERS[event](payload, repo)
    except ValidationError:
        raise ValueError("github webhook payload is missing required fields") from None


def document_from_issue_row(item: object, *, repo: str) -> SourceDocument | None:
    """Map one issues-list row. Pull requests are skipped because their id is an issue id."""
    if not isinstance(item, dict):
        raise ValueError("github issue list item is missing required fields")
    try:
        thread = GithubThread.model_validate(item)
    except ValidationError:
        raise ValueError("github issue list item is missing required fields") from None
    if thread.pull_request is not None:
        return None
    return _thread_document(
        thread,
        kind=DocumentKind.ISSUE,
        prefix="issue",
        repo=repo,
        deleted=False,
    )


def _issues(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _IssueEvent.model_validate(payload)
    return (
        _thread_document(
            event.issue,
            kind=DocumentKind.ISSUE,
            prefix="issue",
            repo=repo,
            deleted=event.action == "deleted",
        ),
    )


def _issue_comment(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _IssueCommentEvent.model_validate(payload)
    return (
        _comment_document(
            event.comment,
            kind=DocumentKind.ISSUE_COMMENT,
            prefix="issue_comment",
            repo=repo,
            deleted=event.action == "deleted",
            metadata={"issue_number": event.issue.number},
        ),
    )


def _pull_request(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _PullRequestEvent.model_validate(payload)
    return (
        _thread_document(
            event.pull_request,
            kind=DocumentKind.PR,
            prefix="pr",
            repo=repo,
            deleted=event.action == "deleted",
        ),
    )


def _review(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _ReviewEvent.model_validate(payload)
    metadata: dict[str, Any] = {"pull_number": event.pull_request.number}
    if event.review.state is not None:
        metadata["state"] = event.review.state
    return (
        _document(
            external_id=f"pr_review:{event.review.id}",
            kind=DocumentKind.PR_REVIEW,
            title=None,
            body=event.review.body,
            url=event.review.html_url,
            author=_user_author(event.review.user),
            created_at=event.review.submitted_at,
            updated_at=event.review.submitted_at,
            deleted=False,
            repo=repo,
            metadata=metadata,
        ),
    )


def _review_comment(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _ReviewCommentEvent.model_validate(payload)
    return (
        _comment_document(
            event.comment,
            kind=DocumentKind.PR_COMMENT,
            prefix="pr_comment",
            repo=repo,
            deleted=event.action == "deleted",
            metadata={"pull_number": event.pull_request.number},
        ),
    )


def _push(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _PushEvent.model_validate(payload)
    metadata: dict[str, Any] = {}
    if event.ref is not None:
        metadata["ref"] = event.ref
    documents: list[SourceDocument] = []
    for commit in event.commits:
        message = _blank(commit.message)
        title = None if message is None else message.split("\n", 1)[0]
        documents.append(
            _document(
                external_id=f"commit:{commit.id}",
                kind=DocumentKind.COMMIT,
                title=title,
                body=message,
                url=commit.url,
                author=_commit_author(commit.author),
                created_at=commit.timestamp,
                updated_at=commit.timestamp,
                deleted=False,
                repo=repo,
                metadata=metadata,
            )
        )
    return tuple(documents)


def _discussion(payload: dict[str, Any], repo: str) -> tuple[SourceDocument, ...]:
    event = _DiscussionEvent.model_validate(payload)
    metadata: dict[str, Any] = {"number": event.discussion.number}
    if event.discussion.state is not None:
        metadata["state"] = event.discussion.state
    return (
        _document(
            external_id=f"discussion:{event.discussion.id}",
            kind=DocumentKind.DISCUSSION,
            title=event.discussion.title,
            body=event.discussion.body,
            url=event.discussion.html_url,
            author=_user_author(event.discussion.user),
            created_at=event.discussion.created_at,
            updated_at=event.discussion.updated_at,
            deleted=event.action == "deleted",
            repo=repo,
            metadata=metadata,
        ),
    )


_HANDLERS = {
    "issues": _issues,
    "issue_comment": _issue_comment,
    "pull_request": _pull_request,
    "pull_request_review": _review,
    "pull_request_review_comment": _review_comment,
    "push": _push,
    "discussion": _discussion,
}


def _thread_document(
    thread: GithubThread,
    *,
    kind: DocumentKind,
    prefix: str,
    repo: str,
    deleted: bool,
) -> SourceDocument:
    metadata: dict[str, Any] = {"number": thread.number}
    if thread.state is not None:
        metadata["state"] = thread.state
    return _document(
        external_id=f"{prefix}:{thread.id}",
        kind=kind,
        title=thread.title,
        body=thread.body,
        url=thread.html_url,
        author=_user_author(thread.user),
        created_at=thread.created_at,
        updated_at=thread.updated_at,
        deleted=deleted,
        repo=repo,
        metadata=metadata,
    )


def _comment_document(
    comment: GithubComment,
    *,
    kind: DocumentKind,
    prefix: str,
    repo: str,
    deleted: bool,
    metadata: dict[str, Any],
) -> SourceDocument:
    return _document(
        external_id=f"{prefix}:{comment.id}",
        kind=kind,
        title=None,
        body=comment.body,
        url=comment.html_url,
        author=_user_author(comment.user),
        created_at=comment.created_at,
        updated_at=comment.updated_at,
        deleted=deleted,
        repo=repo,
        metadata=metadata,
    )


def _document(
    *,
    external_id: str,
    kind: DocumentKind,
    title: str | None,
    body: str | None,
    url: str | None,
    author: SourceAuthor | None,
    created_at: datetime,
    updated_at: datetime,
    deleted: bool,
    repo: str,
    metadata: dict[str, Any],
) -> SourceDocument:
    return SourceDocument(
        external_id=external_id,
        kind=kind,
        title=_blank(title),
        body=_blank(body),
        url=url,
        author=author,
        created_at=created_at,
        updated_at=updated_at,
        deleted_at=updated_at if deleted else None,
        acl_principals=(f"github:repo:{repo}",),
        metadata=metadata,
    )


def _user_author(user: GithubUser | None) -> SourceAuthor | None:
    if user is None:
        return None
    return SourceAuthor(source="github", external_id=str(user.id), handle=user.login)


def _commit_author(author: GithubCommitUser | None) -> SourceAuthor | None:
    if author is None:
        return None
    external_id = author.username or author.email
    if external_id is None:
        return None
    return SourceAuthor(source="github", external_id=external_id, handle=author.username)


def _repository_name(payload: dict[str, Any]) -> str | None:
    repository = payload.get("repository")
    if not isinstance(repository, dict):
        return None
    full_name = repository.get("full_name")
    if not isinstance(full_name, str) or not full_name:
        return None
    return full_name


def _blank(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    return value
