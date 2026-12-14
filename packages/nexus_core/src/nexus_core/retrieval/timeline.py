"""Documents inside a time window. The ACL filter is inside the query."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import bindparam, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.db.enums import DocumentKind
from nexus_core.db.models import Document

TIMELINE_LIMIT = 40
TEXT_CAP = 2000


class TimelineEvent:
    """One document the caller is allowed to read."""

    __slots__ = (
        "cluster",
        "created_at",
        "document_id",
        "external_id",
        "kind",
        "text",
        "title",
        "url",
    )

    def __init__(
        self,
        *,
        document_id: uuid.UUID,
        kind: str,
        title: str,
        text: str,
        url: str | None,
        created_at: datetime,
        external_id: str,
        cluster: str,
    ) -> None:
        self.document_id = document_id
        self.kind = kind
        self.title = title
        self.text = text
        self.url = url
        self.created_at = created_at
        self.external_id = external_id
        self.cluster = cluster


def timeline_statement(
    *,
    keyword: bool = False,
) -> Select[
    uuid.UUID,
    DocumentKind,
    str | None,
    str | None,
    str | None,
    datetime,
    str,
    dict[str, Any],
]:
    """Documents that overlap the window and the caller's principals."""
    filters = [
        Document.org_id == bindparam("org_id"),
        Document.deleted_at.is_(None),
        Document.acl_principals.overlap(bindparam("principals")),
        Document.created_at <= bindparam("window_end"),
        Document.updated_at >= bindparam("window_start"),
    ]
    if keyword:
        tsquery = func.plainto_tsquery("english", bindparam("query_text"))
        blob = func.concat(
            func.coalesce(Document.title, ""),
            " ",
            func.coalesce(Document.body, ""),
        )
        filters.append(func.to_tsvector("english", blob).op("@@")(tsquery))
    return (
        select(
            Document.id,
            Document.kind,
            Document.title,
            Document.body,
            Document.url,
            Document.created_at,
            Document.external_id,
            Document.metadata_json,
        )
        .where(*filters)
        .order_by(Document.created_at, Document.id)
        .limit(TIMELINE_LIMIT)
    )


async def load_timeline(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    principals: Sequence[str],
    start: datetime,
    end: datetime,
    keyword: str,
) -> list[TimelineEvent]:
    """Return windowed documents. An empty ACL runs no query."""
    allowed = tuple(dict.fromkeys(item.strip() for item in principals if item.strip()))
    if not allowed:
        return []
    params: dict[str, object] = {
        "org_id": org_id,
        "principals": list(allowed),
        "window_start": start,
        "window_end": end,
    }
    cleaned = keyword.strip()
    if cleaned:
        params["query_text"] = cleaned
    rows = (await session.execute(timeline_statement(keyword=bool(cleaned)), params)).all()
    return events_from_rows(rows)


def events_from_rows(rows: Sequence[object]) -> list[TimelineEvent]:
    """Read timeline columns. A malformed row is rejected without its text."""
    found: dict[uuid.UUID, TimelineEvent] = {}
    for row in rows:
        event = _event(row)
        found.setdefault(event.document_id, event)
    ordered = sorted(found.values(), key=lambda event: (event.created_at, str(event.document_id)))
    return ordered


def _event(row: object) -> TimelineEvent:
    if isinstance(row, str) or not isinstance(row, Sequence):
        raise ValueError("timeline row is invalid")
    values = tuple(row)
    if len(values) < 8:
        raise ValueError("timeline row is invalid")
    document_id, kind, title, body, url, created_at, external_id, metadata = values[:8]
    if not isinstance(document_id, uuid.UUID) or not isinstance(created_at, datetime):
        raise ValueError("timeline row is invalid")
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError("timeline row is invalid")
    if not isinstance(external_id, str):
        raise ValueError("timeline row is invalid")
    kind_text = kind.value if isinstance(kind, Enum) else kind
    if not isinstance(kind_text, str):
        raise ValueError("timeline row is invalid")
    if title is not None and not isinstance(title, str):
        raise ValueError("timeline row is invalid")
    if body is not None and not isinstance(body, str):
        raise ValueError("timeline row is invalid")
    if url is not None and not isinstance(url, str):
        raise ValueError("timeline row is invalid")
    if not isinstance(metadata, dict):
        raise ValueError("timeline row is invalid")
    return TimelineEvent(
        document_id=document_id,
        kind=kind_text,
        title=title or "",
        text=_quotable(
            title if isinstance(title, str) else None, body if isinstance(body, str) else None
        ),
        url=url,
        created_at=created_at,
        external_id=external_id,
        cluster=_cluster(kind_text, external_id, metadata),
    )


def _quotable(title: str | None, body: str | None) -> str:
    parts = [part.strip() for part in (title, body) if part and part.strip()]
    return "\n".join(parts)[:TEXT_CAP]


def _cluster(kind: str, external_id: str, metadata: dict[str, Any]) -> str:
    if kind in {"pr", "pr_review", "pr_comment"}:
        number = _number(metadata, "pull_number", "number" if kind == "pr" else "pull_number")
        if number is not None:
            return f"pull:{number}"
    if kind in {"issue", "issue_comment"}:
        keys = ("issue_number", "number") if kind == "issue" else ("issue_number",)
        number = _number(metadata, *keys)
        if number is not None:
            return f"issue:{number}"
    if kind in {"slack_message", "slack_thread"}:
        thread = metadata.get("thread_ts")
        channel = _slack_channel(external_id)
        if isinstance(thread, str) and channel and _token(thread):
            return f"slack:{channel}:{thread}"
    safe = external_id if _token(external_id.replace(":", "")) else "document"
    return f"doc:{safe}"[:200]


def _number(metadata: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isascii() and value.isdigit():
            return int(value)
    return None


def _slack_channel(external_id: str) -> str | None:
    if not external_id.startswith("slack:"):
        return None
    channel = external_id.removeprefix("slack:").split(":", 1)[0]
    if channel.isalnum():
        return channel
    return None


def _token(value: str) -> bool:
    if not value or not value.isascii() or len(value) > 80:
        return False
    return all(ord(char) >= 32 for char in value)
