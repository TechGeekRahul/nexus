"""Map Jira issues and comments onto source documents."""

from datetime import datetime
from typing import Any

from nexus_core.connectors.documents import SourceAuthor, SourceDocument
from nexus_core.db.enums import DocumentKind

_ISSUE_EVENTS = frozenset({"jira:issue_created", "jira:issue_updated", "jira:issue_deleted"})
_COMMENT_EVENTS = frozenset({"comment_created", "comment_updated", "comment_deleted"})


def documents_from_webhook(payload: dict[str, Any]) -> tuple[SourceDocument, ...]:
    """Map one verified Jira webhook. Unknown events yield nothing."""
    event = payload.get("webhookEvent")
    if not isinstance(event, str):
        return ()
    deleted = event.endswith("_deleted")
    if event in _COMMENT_EVENTS:
        return (
            document_from_comment(payload.get("comment"), payload.get("issue"), deleted=deleted),
        )
    if event in _ISSUE_EVENTS:
        return (document_from_issue(payload.get("issue"), deleted=deleted),)
    return ()


def document_from_issue(issue: object, *, deleted: bool = False) -> SourceDocument:
    """Map one issue. The description may be plain text or Atlassian document JSON."""
    if not isinstance(issue, dict):
        raise ValueError("jira issue is invalid")
    identity = _identity(issue.get("id"))
    key = _issue_key(issue.get("key"))
    fields = issue.get("fields")
    if not isinstance(fields, dict):
        raise ValueError("jira issue is invalid")
    project = _project_key(_project(fields))
    summary = fields.get("summary")
    title = summary.strip() if isinstance(summary, str) and summary.strip() else None
    return _document(
        external_id=f"jira:{identity}",
        kind=DocumentKind.JIRA_TICKET,
        title=title,
        body=plain_text(fields.get("description")),
        author=_author(fields.get("reporter")),
        created_at=_time(fields.get("created")),
        updated_at=_time(fields.get("updated")),
        deleted=deleted,
        project=project,
        metadata={"issue_key": key, "project": project},
    )


def document_from_comment(
    comment: object, issue: object, *, deleted: bool = False
) -> SourceDocument:
    """Map one comment onto the issue it belongs to."""
    if not isinstance(comment, dict) or not isinstance(issue, dict):
        raise ValueError("jira comment is invalid")
    identity = _identity(comment.get("id"))
    issue_id = _identity(issue.get("id"))
    key = _issue_key(issue.get("key"))
    fields = issue.get("fields")
    project = _project_key(_project(fields) if isinstance(fields, dict) else None)
    created_at = _time(comment.get("created"))
    updated_raw = comment.get("updated")
    updated_at = created_at if updated_raw is None else _time(updated_raw)
    return _document(
        external_id=f"jira_comment:{identity}",
        kind=DocumentKind.JIRA_COMMENT,
        title=None,
        body=plain_text(comment.get("body")),
        author=_author(comment.get("author")),
        created_at=created_at,
        updated_at=updated_at,
        deleted=deleted,
        project=project,
        metadata={
            "issue_key": key,
            "project": project,
            "issue_external_id": f"jira:{issue_id}",
        },
    )


def plain_text(value: object) -> str | None:
    """Flatten a string or an Atlassian document into text."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    chunks: list[str] = []
    _walk(value, chunks, 0)
    text = "".join(chunks).strip()
    return text or None


def _walk(node: object, chunks: list[str], depth: int) -> None:
    if depth > 20:
        return
    if isinstance(node, list):
        for child in node:
            _walk(child, chunks, depth + 1)
        return
    if not isinstance(node, dict):
        return
    text = node.get("text")
    if isinstance(text, str):
        chunks.append(text)
    content = node.get("content")
    if isinstance(content, list):
        for child in content:
            _walk(child, chunks, depth + 1)
        if node.get("type") in {"paragraph", "heading", "listItem"}:
            chunks.append("\n")


def _document(
    *,
    external_id: str,
    kind: DocumentKind,
    title: str | None,
    body: str | None,
    author: SourceAuthor | None,
    created_at: datetime,
    updated_at: datetime,
    deleted: bool,
    project: str,
    metadata: dict[str, Any],
) -> SourceDocument:
    return SourceDocument(
        external_id=external_id,
        kind=kind,
        title=title,
        body=body,
        author=author,
        created_at=created_at,
        updated_at=updated_at,
        deleted_at=updated_at if deleted else None,
        acl_principals=(f"jira:project:{project}",),
        metadata=metadata,
    )


def _author(value: object) -> SourceAuthor | None:
    if not isinstance(value, dict):
        return None
    account = value.get("accountId")
    if not isinstance(account, str) or not account or len(account) > 128:
        return None
    name = value.get("displayName")
    handle = name.strip() if isinstance(name, str) and name.strip() and "@" not in name else None
    return SourceAuthor(source="jira", external_id=account, handle=handle)


def _project(fields: dict[str, Any]) -> object:
    project = fields.get("project")
    if isinstance(project, dict):
        return project.get("key")
    return None


def _project_key(value: object) -> str:
    if not isinstance(value, str) or not _project_token(value):
        raise ValueError("jira issue is invalid")
    return value


def _issue_key(value: object) -> str:
    if not isinstance(value, str) or "-" not in value:
        raise ValueError("jira issue is invalid")
    project, separator, number = value.rpartition("-")
    if not separator or not _project_token(project) or not number.isdigit():
        raise ValueError("jira issue is invalid")
    return value


def _identity(value: object) -> str:
    if isinstance(value, bool):
        raise ValueError("jira issue is invalid")
    if isinstance(value, int) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isdigit():
        return value
    raise ValueError("jira issue is invalid")


def _time(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("jira issue is invalid")
    text = value.replace("Z", "+00:00")
    if len(text) >= 5 and text[-5] in "+-" and text[-3] != ":":
        text = f"{text[:-2]}:{text[-2:]}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("jira issue is invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("jira issue is invalid")
    return parsed


def _project_token(value: str) -> bool:
    if not value.isascii() or not value[:1].isalpha():
        return False
    return value.replace("_", "").isalnum() and len(value) <= 20
