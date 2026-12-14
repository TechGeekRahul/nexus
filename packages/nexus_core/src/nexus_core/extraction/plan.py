"""Turn a validated extraction into decision rows and graph writes."""

import uuid
from collections.abc import Callable, Sequence
from datetime import datetime

from nexus_core.db.enums import DecisionStatus, EvidenceRelation, ParticipantRole
from nexus_core.extraction.models import (
    Conversation,
    DecisionPlan,
    KnownDecision,
    KnownEvidence,
    NewPerson,
    PlannedDecision,
    PlannedEvidence,
    PlannedParticipant,
    PlannedSupersession,
    ThreadDocument,
    empty_plan,
)
from nexus_core.extraction.schema import ExtractedDecision, ExtractionResult
from nexus_core.graph.cypher import merge_statements
from nexus_core.graph.model import EdgeType, GraphEdge, GraphNode, GraphWrite, NodeLabel
from nexus_core.graph.project import person_display_name, person_identity_key, repo_from_acl
from nexus_core.guardrails.output import follows_untrusted_instruction

_OPEN = frozenset({DecisionStatus.PROPOSED, DecisionStatus.ACCEPTED})
_MIN_TEXT = 8


def plan_decisions(
    conversation: Conversation,
    extracted: ExtractionResult,
    known: tuple[KnownDecision, ...],
    *,
    ids: Callable[[], uuid.UUID] | None = None,
) -> DecisionPlan:
    """Keep a decision only when its quote is an exact span of a document in the conversation."""
    catalogue = list(known)
    people: list[NewPerson] = []
    decisions: list[PlannedDecision] = []
    supersessions: list[PlannedSupersession] = []
    writes: list[GraphWrite] = []
    linked: dict[uuid.UUID, uuid.UUID] = {}
    for item in extracted.decisions:
        planned = _one(conversation, item, catalogue, people, linked, ids)
        if planned is None:
            continue
        decision, supersession, graph = planned
        decisions.append(decision)
        writes.extend(graph)
        if supersession is not None:
            supersessions.append(supersession)
    if not decisions and not supersessions and not people:
        return empty_plan(tuple(catalogue))
    return DecisionPlan(
        people=tuple(people),
        decisions=tuple(decisions),
        supersessions=tuple(supersessions),
        writes=tuple(writes),
        known=tuple(catalogue),
    )


def _one(
    conversation: Conversation,
    item: ExtractedDecision,
    catalogue: list[KnownDecision],
    people: list[NewPerson],
    linked: dict[uuid.UUID, uuid.UUID],
    ids: Callable[[], uuid.UUID] | None,
) -> tuple[PlannedDecision, PlannedSupersession | None, tuple[GraphWrite, ...]] | None:
    statement = item.statement.strip()
    if len(statement) < _MIN_TEXT:
        return None
    located = _locate(item.quote.strip(), conversation.documents)
    if located is None:
        return None
    document, quote = located
    if follows_untrusted_instruction(statement, quote):
        return None
    if item.rationale is not None and follows_untrusted_instruction(item.rationale, quote):
        return None
    existing = _find(statement, catalogue)
    decision_id = existing.decision_id if existing is not None else _fresh(ids)
    participants, deciders = _participants(conversation, item, people, linked, ids)
    evidence = _establishes(existing, decision_id, document.document_id, quote)
    planned = PlannedDecision(
        decision_id=decision_id,
        org_id=conversation.org_id,
        statement=existing.statement if existing is not None else statement,
        rationale=item.rationale,
        status=existing.status if existing is not None else item.status,
        decided_at=item.decided_at,
        confidence=item.confidence,
        create=existing is None,
        participants=participants,
        evidence=evidence,
    )
    _remember(catalogue, planned, existing)
    supersession = _supersede(item, planned, document, quote, catalogue)
    graph = _graph(conversation, planned, document, deciders, supersession, catalogue)
    return planned, supersession, graph


def _participants(
    conversation: Conversation,
    item: ExtractedDecision,
    people: list[NewPerson],
    linked: dict[uuid.UUID, uuid.UUID],
    ids: Callable[[], uuid.UUID] | None,
) -> tuple[tuple[PlannedParticipant, ...], tuple[GraphNode, ...]]:
    rows: list[PlannedParticipant] = []
    deciders: list[GraphNode] = []
    seen: set[tuple[uuid.UUID, ParticipantRole]] = set()
    for participant in item.participants:
        resolved = _resolve(conversation, participant.handle, people, linked, ids)
        if resolved is None:
            continue
        person_id, node = resolved
        key = (person_id, participant.role)
        if key in seen:
            continue
        seen.add(key)
        rows.append(PlannedParticipant(person_id=person_id, role=participant.role))
        if participant.role is ParticipantRole.DECIDER and node is not None:
            deciders.append(node)
    return tuple(rows), tuple(deciders)


def _resolve(
    conversation: Conversation,
    handle: str,
    people: list[NewPerson],
    linked: dict[uuid.UUID, uuid.UUID],
    ids: Callable[[], uuid.UUID] | None,
) -> tuple[uuid.UUID, GraphNode | None] | None:
    wanted = handle.strip().casefold()
    if not wanted or "@" in wanted:
        return None
    for document in conversation.documents:
        display = person_display_name(document.author_handle)
        if display is None or display.casefold() != wanted:
            continue
        person_id = _person_id(conversation.org_id, document, people, linked, ids, display)
        if person_id is None:
            continue
        node = _person_node(document, display, conversation.acl)
        return person_id, node
    return None


def _person_id(
    org_id: uuid.UUID,
    document: ThreadDocument,
    people: list[NewPerson],
    linked: dict[uuid.UUID, uuid.UUID],
    ids: Callable[[], uuid.UUID] | None,
    display: str,
) -> uuid.UUID | None:
    if document.author_person_id is not None:
        return document.author_person_id
    if document.identity_id is None:
        return None
    existing = linked.get(document.identity_id)
    if existing is not None:
        return existing
    person_id = _fresh(ids)
    linked[document.identity_id] = person_id
    people.append(
        NewPerson(
            person_id=person_id,
            org_id=org_id,
            identity_id=document.identity_id,
            display_name=display,
        )
    )
    return person_id


def _person_node(document: ThreadDocument, display: str, acl: tuple[str, ...]) -> GraphNode | None:
    key = person_identity_key(document.author_source, document.author_external_id)
    if key is None:
        return None
    return GraphNode(label=NodeLabel.PERSON, key=key, name=display, acl=acl)


def _establishes(
    existing: KnownDecision | None,
    decision_id: uuid.UUID,
    document_id: uuid.UUID,
    quote: str,
) -> tuple[PlannedEvidence, ...]:
    if _has_evidence(existing, document_id, EvidenceRelation.ESTABLISHES):
        return ()
    return (
        PlannedEvidence(
            decision_id=decision_id,
            document_id=document_id,
            quote=quote,
            relation=EvidenceRelation.ESTABLISHES,
        ),
    )


def _remember(
    catalogue: list[KnownDecision],
    planned: PlannedDecision,
    existing: KnownDecision | None,
) -> None:
    evidence = list(existing.evidence if existing is not None else ())
    evidence.extend(
        KnownEvidence(document_id=item.document_id, relation=item.relation)
        for item in planned.evidence
    )
    _replace(
        catalogue,
        KnownDecision(
            decision_id=planned.decision_id,
            statement=planned.statement,
            status=planned.status,
            evidence=tuple(evidence),
        ),
    )


def _supersede(
    item: ExtractedDecision,
    planned: PlannedDecision,
    document: ThreadDocument,
    quote: str,
    catalogue: list[KnownDecision],
) -> PlannedSupersession | None:
    if not item.supersedes_statement:
        return None
    prior = _find(item.supersedes_statement, catalogue)
    if prior is None or prior.decision_id == planned.decision_id or prior.status not in _OPEN:
        return None
    evidence: PlannedEvidence | None = None
    rows = list(prior.evidence)
    if not _has_evidence(prior, document.document_id, EvidenceRelation.SUPERSEDES):
        evidence = PlannedEvidence(
            decision_id=prior.decision_id,
            document_id=document.document_id,
            quote=quote,
            relation=EvidenceRelation.SUPERSEDES,
        )
        rows.append(
            KnownEvidence(document_id=document.document_id, relation=EvidenceRelation.SUPERSEDES)
        )
    _replace(
        catalogue,
        prior.model_copy(update={"status": DecisionStatus.SUPERSEDED, "evidence": tuple(rows)}),
    )
    return PlannedSupersession(
        decision_id=prior.decision_id,
        superseded_by_id=planned.decision_id,
        evidence=evidence,
    )


def _graph(
    conversation: Conversation,
    planned: PlannedDecision,
    document: ThreadDocument,
    deciders: tuple[GraphNode, ...],
    supersession: PlannedSupersession | None,
    catalogue: Sequence[KnownDecision],
) -> tuple[GraphWrite, ...]:
    decision = GraphNode(
        label=NodeLabel.DECISION,
        key=f"decision:{planned.decision_id}",
        name=planned.statement,
        acl=conversation.acl,
    )
    nodes: list[GraphNode] = [decision, *deciders]
    moment = planned.decided_at or document.created_at
    edges = [
        _edge(
            conversation,
            EdgeType.DECIDED,
            person,
            decision,
            moment,
            document.updated_at,
            planned.confidence,
        )
        for person in deciders
    ]
    repo_name = repo_from_acl(conversation.acl)
    if repo_name is not None:
        repo = GraphNode(label=NodeLabel.REPO, key=repo_name, name=repo_name, acl=conversation.acl)
        nodes.append(repo)
        edges.append(
            _edge(
                conversation,
                EdgeType.RELATES_TO,
                decision,
                repo,
                moment,
                document.updated_at,
                planned.confidence,
            )
        )
    if supersession is not None:
        prior = _by_id(catalogue, supersession.decision_id)
        if prior is not None:
            older = GraphNode(
                label=NodeLabel.DECISION,
                key=f"decision:{prior.decision_id}",
                name=prior.statement,
                acl=conversation.acl,
            )
            nodes.append(older)
            edges.append(
                _edge(
                    conversation,
                    EdgeType.SUPERSEDES,
                    decision,
                    older,
                    moment,
                    document.updated_at,
                    planned.confidence,
                )
            )
    return merge_statements(
        conversation.org_id, str(document.document_id), _dedupe(nodes), tuple(edges)
    )


def _edge(
    conversation: Conversation,
    edge_type: EdgeType,
    origin: GraphNode,
    target: GraphNode,
    valid_from: datetime,
    observed_at: datetime,
    confidence: float,
) -> GraphEdge:
    return GraphEdge(
        type=edge_type,
        source=origin,
        target=target,
        valid_from=valid_from,
        observed_at=observed_at,
        confidence=confidence,
        acl=conversation.acl,
    )


def _locate(quote: str, documents: Sequence[ThreadDocument]) -> tuple[ThreadDocument, str] | None:
    if len(quote) < _MIN_TEXT:
        return None
    for document in documents:
        for part in (document.title, document.body):
            if part and quote in part:
                return document, quote
    return None


def _find(statement: str, catalogue: Sequence[KnownDecision]) -> KnownDecision | None:
    target = _normalize(statement)
    if not target:
        return None
    for item in catalogue:
        if _normalize(item.statement) == target:
            return item
    return None


def _by_id(catalogue: Sequence[KnownDecision], decision_id: uuid.UUID) -> KnownDecision | None:
    for item in catalogue:
        if item.decision_id == decision_id:
            return item
    return None


def _has_evidence(
    existing: KnownDecision | None,
    document_id: uuid.UUID,
    relation: EvidenceRelation,
) -> bool:
    if existing is None:
        return False
    return any(
        item.document_id == document_id and item.relation is relation for item in existing.evidence
    )


def _replace(catalogue: list[KnownDecision], updated: KnownDecision) -> None:
    for index, item in enumerate(catalogue):
        if item.decision_id == updated.decision_id:
            catalogue[index] = updated
            return
    catalogue.append(updated)


def _normalize(statement: str) -> str:
    collapsed = " ".join(statement.casefold().split())
    return collapsed.strip(" .!?")


def _fresh(ids: Callable[[], uuid.UUID] | None) -> uuid.UUID:
    if ids is None:
        return uuid.uuid4()
    return ids()


def _dedupe(nodes: list[GraphNode]) -> tuple[GraphNode, ...]:
    found: dict[tuple[NodeLabel, str], GraphNode] = {}
    for node in nodes:
        found[(node.label, node.key)] = node
    return tuple(found.values())
