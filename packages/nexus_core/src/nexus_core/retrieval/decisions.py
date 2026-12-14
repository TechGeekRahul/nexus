"""Decision lookup. The ACL filter is inside the query."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from enum import Enum

from sqlalchemy import bindparam, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.db.enums import DecisionStatus
from nexus_core.db.models import Decision, DecisionEvidence, Document
from nexus_core.retrieval.hybrid import normalize_request

DECISION_CANDIDATES = 16
DECISION_LIMIT = 8
VISIBLE_CANDIDATES = 80
VISIBLE_LIMIT = 40


class DecisionHit:
    """One decision the caller is allowed to see, with the quote that supports it."""

    __slots__ = ("decision_id", "quote", "statement", "status", "title", "url")

    def __init__(
        self,
        *,
        decision_id: uuid.UUID,
        statement: str,
        status: str,
        quote: str,
        url: str | None,
        title: str | None,
    ) -> None:
        self.decision_id = decision_id
        self.statement = statement
        self.status = status
        self.quote = quote
        self.url = url
        self.title = title


def decision_lookup_statement(
    *,
    temporal: bool = False,
) -> Select[uuid.UUID, str, DecisionStatus, str, str | None, str | None]:
    """Decisions whose evidence document is inside the caller's ACL."""
    tsquery = func.plainto_tsquery("english", bindparam("query_text"))
    statement_match = func.to_tsvector("english", Decision.statement).op("@@")(tsquery)
    quote_match = func.to_tsvector("english", DecisionEvidence.quote).op("@@")(tsquery)
    filters = [
        Decision.org_id == bindparam("org_id"),
        Document.org_id == bindparam("org_id"),
        Document.deleted_at.is_(None),
        Document.acl_principals.overlap(bindparam("principals")),
        or_(statement_match, quote_match),
    ]
    if temporal:
        filters.append(
            or_(Decision.decided_at.is_(None), Decision.decided_at <= bindparam("as_of"))
        )
    return (
        select(
            Decision.id,
            Decision.statement,
            Decision.status,
            DecisionEvidence.quote,
            Document.url,
            Document.title,
        )
        .join(DecisionEvidence, DecisionEvidence.decision_id == Decision.id)
        .join(Document, Document.id == DecisionEvidence.document_id)
        .where(*filters)
        .order_by(Decision.decided_at.desc())
        .limit(DECISION_CANDIDATES)
    )


async def lookup_decisions(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    query: str,
    principals: Sequence[str],
    as_of: datetime | None = None,
    limit: int = DECISION_LIMIT,
) -> list[DecisionHit]:
    """Return decisions the caller can read. An empty ACL runs no query."""
    request = normalize_request(query, principals)
    if request is None or limit < 1:
        return []
    cleaned, allowed = request
    params: dict[str, object] = {
        "org_id": org_id,
        "principals": list(allowed),
        "query_text": cleaned,
    }
    if as_of is not None:
        params["as_of"] = as_of
    rows = (
        await session.execute(decision_lookup_statement(temporal=as_of is not None), params)
    ).all()
    return decision_hits_from_rows(rows, limit=limit)


def visible_decisions_statement() -> Select[
    uuid.UUID, str, DecisionStatus, str, str | None, str | None
]:
    """Decisions the caller can read, newest first. There is no search text."""
    return (
        select(
            Decision.id,
            Decision.statement,
            Decision.status,
            DecisionEvidence.quote,
            Document.url,
            Document.title,
        )
        .join(DecisionEvidence, DecisionEvidence.decision_id == Decision.id)
        .join(Document, Document.id == DecisionEvidence.document_id)
        .where(
            Decision.org_id == bindparam("org_id"),
            Document.org_id == bindparam("org_id"),
            Document.deleted_at.is_(None),
            Document.acl_principals.overlap(bindparam("principals")),
        )
        .order_by(Decision.decided_at.desc().nulls_last(), Decision.id)
        .limit(VISIBLE_CANDIDATES)
    )


async def list_visible_decisions(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    principals: Sequence[str],
    limit: int = VISIBLE_LIMIT,
) -> list[DecisionHit]:
    """Return decisions inside the ACL. An empty ACL runs no query."""
    allowed = tuple(item.strip() for item in principals if item.strip())
    if not allowed or limit < 1:
        return []
    rows = (
        await session.execute(
            visible_decisions_statement(),
            {"org_id": org_id, "principals": list(allowed)},
        )
    ).all()
    return decision_hits_from_rows(rows, limit=limit)


def decision_hits_from_rows(rows: Sequence[object], *, limit: int) -> list[DecisionHit]:
    """Keep the first allowed quote for each decision."""
    found: dict[uuid.UUID, DecisionHit] = {}
    for row in rows:
        hit = _hit(row)
        found.setdefault(hit.decision_id, hit)
        if len(found) >= limit:
            break
    return list(found.values())


def _hit(row: object) -> DecisionHit:
    if isinstance(row, str) or not isinstance(row, Sequence):
        raise ValueError("decision row is invalid")
    values = tuple(row)
    if len(values) < 6:
        raise ValueError("decision row is invalid")
    decision_id, statement, status, quote, url, title = values[:6]
    if not isinstance(decision_id, uuid.UUID) or not isinstance(statement, str):
        raise ValueError("decision row is invalid")
    if not isinstance(quote, str):
        raise ValueError("decision row is invalid")
    status_text = status.value if isinstance(status, Enum) else status
    if not isinstance(status_text, str):
        raise ValueError("decision row is invalid")
    if url is not None and not isinstance(url, str):
        raise ValueError("decision row is invalid")
    if title is not None and not isinstance(title, str):
        raise ValueError("decision row is invalid")
    return DecisionHit(
        decision_id=decision_id,
        statement=statement,
        status=status_text,
        quote=quote,
        url=url,
        title=title,
    )
