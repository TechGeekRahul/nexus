"""Extract decisions from one source. The job is idempotent."""

import uuid
from collections.abc import Sequence
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.config import Settings
from nexus_core.db.models import Decision, DecisionEvidence, Document, Identity, Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.extraction import (
    KnownDecision,
    ThreadDocument,
    apply_decision_plan,
    extract_conversation,
    group_conversations,
)
from nexus_core.extraction.models import KnownEvidence
from nexus_core.extraction.store import (
    decisions_for_org_statement,
    evidence_for_decisions_statement,
)
from nexus_core.graph import Neo4jGraph, constraint_statements
from nexus_core.llm import CANDIDATE_PROMPT, EXTRACT_PROMPT, build_completer, load_prompt

log = structlog.get_logger()

EXTRACT_BATCH = 50


async def extract_decisions(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Read conversations for one source and store grounded decisions."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("source id is not a uuid") from None

    graph: Neo4jGraph | None = None
    engine = create_db_engine(settings.database_url)
    extracted = 0
    reused = 0
    skipped = 0
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            source = await session.get(Source, source_uuid)
            if source is None:
                raise RuntimeError("source was not found")
            documents = await _load_documents(session, source_uuid)
            known = list(await _load_known(session, source.org_id))
            await session.commit()
            graph = Neo4jGraph.connect(settings)
            await graph.execute(constraint_statements())
            fast = build_completer(settings, tier="fast")
            smart = build_completer(settings, tier="smart")
            candidate_prompt = load_prompt(CANDIDATE_PROMPT)
            extract_prompt = load_prompt(EXTRACT_PROMPT)
            for conversation in group_conversations(documents):
                plan = await extract_conversation(
                    conversation,
                    fast=fast,
                    smart=smart,
                    known=tuple(known),
                    candidate_prompt=candidate_prompt,
                    extract_prompt=extract_prompt,
                )
                if not plan.has_work():
                    skipped += 1
                    continue
                await apply_decision_plan(session, plan)
                await session.commit()
                if plan.writes:
                    await graph.execute(plan.writes)
                extracted += plan.created()
                reused += plan.reused()
                known = list(plan.known)
    finally:
        if graph is not None:
            await graph.close()
        await engine.dispose()
    log.info(
        "extract_finished",
        source_id=str(source_uuid),
        extracted=extracted,
        reused=reused,
        skipped=skipped,
    )
    return {"extracted": extracted, "reused": reused, "skipped": skipped}


def source_documents_statement(
    source_id: uuid.UUID,
    after: uuid.UUID | None,
    limit: int,
) -> Select[Document]:
    statement = (
        select(Document).where(Document.source_id == source_id).order_by(Document.id).limit(limit)
    )
    if after is None:
        return statement
    return statement.where(Document.id > after)


def identities_statement(identity_ids: list[uuid.UUID]) -> Select[Identity]:
    return select(Identity).where(Identity.id.in_(identity_ids))


async def _load_documents(session: AsyncSession, source_id: uuid.UUID) -> list[ThreadDocument]:
    documents: list[ThreadDocument] = []
    after: uuid.UUID | None = None
    while True:
        batch = await _load_batch(session, source_id, after)
        if not batch:
            break
        documents.extend(batch)
        if len(batch) < EXTRACT_BATCH:
            break
        after = batch[-1].document_id
    return documents


async def _load_batch(
    session: AsyncSession,
    source_id: uuid.UUID,
    after: uuid.UUID | None,
) -> list[ThreadDocument]:
    rows = (
        await session.scalars(source_documents_statement(source_id, after, EXTRACT_BATCH))
    ).all()
    identity_ids = [
        document.author_identity_id for document in rows if document.author_identity_id is not None
    ]
    identities: dict[uuid.UUID, Identity] = {}
    if identity_ids:
        found = (await session.scalars(identities_statement(identity_ids))).all()
        identities = {row.id: row for row in found}
    loaded: list[ThreadDocument] = []
    for document in rows:
        identity = None
        if document.author_identity_id is not None:
            identity = identities.get(document.author_identity_id)
        loaded.append(_thread_document(document, identity))
    return loaded


async def _load_known(session: AsyncSession, org_id: uuid.UUID) -> tuple[KnownDecision, ...]:
    decisions = (await session.scalars(decisions_for_org_statement(org_id))).all()
    if not decisions:
        return ()
    evidence = (
        await session.scalars(evidence_for_decisions_statement([item.id for item in decisions]))
    ).all()
    return _known(decisions, evidence)


def _known(
    decisions: Sequence[Decision],
    evidence: Sequence[DecisionEvidence],
) -> tuple[KnownDecision, ...]:
    grouped: dict[uuid.UUID, list[KnownEvidence]] = {}
    for item in evidence:
        grouped.setdefault(item.decision_id, []).append(
            KnownEvidence(document_id=item.document_id, relation=item.relation)
        )
    return tuple(
        KnownDecision(
            decision_id=item.id,
            statement=item.statement,
            status=item.status,
            evidence=tuple(grouped.get(item.id, [])),
        )
        for item in decisions
    )


def _thread_document(document: Document, identity: Identity | None) -> ThreadDocument:
    return ThreadDocument(
        document_id=document.id,
        org_id=document.org_id,
        kind=document.kind,
        external_id=document.external_id,
        title=document.title,
        body=document.body,
        created_at=document.created_at,
        updated_at=document.updated_at,
        deleted_at=document.deleted_at,
        acl=tuple(document.acl_principals),
        metadata={key: value for key, value in document.metadata_json.items()},
        identity_id=None if identity is None else identity.id,
        author_person_id=None if identity is None else identity.person_id,
        author_source=None if identity is None else identity.source,
        author_external_id=None if identity is None else identity.external_id,
        author_handle=None if identity is None else identity.handle,
    )
