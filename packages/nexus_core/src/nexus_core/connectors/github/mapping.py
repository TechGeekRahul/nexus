"""Map GitHub webhook and issue payloads onto source documents."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
    submitted_at: datetime | None = None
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
    document = document_from_review_row(
        event.review.model_dump(),
        repo=repo,
        pull_number=event.pull_request.number,
    )
    if document is None:
        return ()
    return (document,)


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


class _GitActor(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str | None = None
    date: datetime | None = None


class _ListedCommitBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: str | None = None
    author: _GitActor | None = None
    committer: _GitActor | None = None


class ListedCommit(BaseModel):
    """One row from the repository commits list."""

    model_config = ConfigDict(extra="ignore")

    sha: str
    html_url: str | None = None
    commit: _ListedCommitBody
    author: GithubUser | None = None


class _DiscussionAuthor(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    login: str | None = None
    database_id: int | None = Field(default=None, alias="databaseId")


class DiscussionNode(BaseModel):
    """One discussion from the GitHub GraphQL connection."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    database_id: int = Field(alias="databaseId")
    number: int
    title: str | None = None
    body: str | None = None
    url: str
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    author: _DiscussionAuthor | None = None


def document_from_pull_row(item: object, *, repo: str) -> SourceDocument:
    thread = _thread_row(item, "github pull list item is missing required fields")
    return _thread_document(thread, kind=DocumentKind.PR, prefix="pr", repo=repo, deleted=False)


def document_from_issue_comment_row(item: object, *, repo: str) -> SourceDocument:
    comment, number = _comment_row(
        item,
        "issue_url",
        "github issue comment is missing required fields",
    )
    return _comment_document(
        comment,
        kind=DocumentKind.ISSUE_COMMENT,
        prefix="issue_comment",
        repo=repo,
        deleted=False,
        metadata={"issue_number": number},
    )


def document_from_review_comment_row(item: object, *, repo: str) -> SourceDocument:
    comment, number = _comment_row(
        item,
        "pull_request_url",
        "github review comment is missing required fields",
    )
    return _comment_document(
        comment,
        kind=DocumentKind.PR_COMMENT,
        prefix="pr_comment",
        repo=repo,
        deleted=False,
        metadata={"pull_number": number},
    )


def document_from_review_row(item: object, *, repo: str, pull_number: int) -> SourceDocument | None:
    if not isinstance(item, dict):
        raise ValueError("github review is missing required fields")
    try:
        review = GithubReview.model_validate(item)
    except ValidationError:
        raise ValueError("github review is missing required fields") from None
    if review.submitted_at is None:
        return None
    metadata: dict[str, Any] = {"pull_number": pull_number}
    if review.state is not None:
        metadata["state"] = review.state.lower()
    return _document(
        external_id=f"pr_review:{review.id}",
        kind=DocumentKind.PR_REVIEW,
        title=None,
        body=review.body,
        url=review.html_url,
        author=_user_author(review.user),
        created_at=review.submitted_at,
        updated_at=review.submitted_at,
        deleted=False,
        repo=repo,
        metadata=metadata,
    )


def document_from_commit_row(item: object, *, repo: str) -> SourceDocument:
    if not isinstance(item, dict):
        raise ValueError("github commit is missing required fields")
    try:
        commit = ListedCommit.model_validate(item)
    except ValidationError:
        raise ValueError("github commit is missing required fields") from None
    author_date = None if commit.commit.author is None else commit.commit.author.date
    committer_date = None if commit.commit.committer is None else commit.commit.committer.date
    created_at = author_date or committer_date
    updated_at = committer_date or author_date
    if created_at is None or updated_at is None:
        raise ValueError("github commit is missing required fields")
    message = _blank(commit.commit.message)
    title = None if message is None else message.split("\n", 1)[0]
    email = None if commit.commit.author is None else commit.commit.author.email
    author = _user_author(commit.author)
    if author is None and email:
        author = SourceAuthor(source="github", external_id=email, handle=None)
    return _document(
        external_id=f"commit:{commit.sha}",
        kind=DocumentKind.COMMIT,
        title=title,
        body=message,
        url=commit.html_url,
        author=author,
        created_at=created_at,
        updated_at=updated_at,
        deleted=False,
        repo=repo,
        metadata={},
    )


def document_from_discussion_node(item: object, *, repo: str) -> SourceDocument:
    if not isinstance(item, dict):
        raise ValueError("github discussion is missing required fields")
    try:
        discussion = DiscussionNode.model_validate(item)
    except ValidationError:
        raise ValueError("github discussion is missing required fields") from None
    author: SourceAuthor | None = None
    if discussion.author is not None:
        external_id = (
            str(discussion.author.database_id)
            if discussion.author.database_id is not None
            else discussion.author.login
        )
        if external_id:
            author = SourceAuthor(
                source="github",
                external_id=external_id,
                handle=discussion.author.login,
            )
    return _document(
        external_id=f"discussion:{discussion.database_id}",
        kind=DocumentKind.DISCUSSION,
        title=discussion.title,
        body=discussion.body,
        url=discussion.url,
        author=author,
        created_at=discussion.created_at,
        updated_at=discussion.updated_at,
        deleted=False,
        repo=repo,
        metadata={"number": discussion.number},
    )


def _thread_row(item: object, message: str) -> GithubThread:
    if not isinstance(item, dict):
        raise ValueError(message)
    try:
        return GithubThread.model_validate(item)
    except ValidationError:
        raise ValueError(message) from None


def _comment_row(item: object, url_key: str, message: str) -> tuple[GithubComment, int]:
    if not isinstance(item, dict):
        raise ValueError(message)
    parent_url = item.get(url_key)
    if not isinstance(parent_url, str):
        raise ValueError(message)
    try:
        comment = GithubComment.model_validate(item)
        number = int(parent_url.rstrip("/").rsplit("/", 1)[-1])
    except (ValidationError, ValueError):
        raise ValueError(message) from None
    return comment, number
