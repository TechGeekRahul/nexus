"""Conversations and the rows a decision plan will write."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from nexus_core.db.enums import DecisionStatus, DocumentKind, EvidenceRelation, ParticipantRole
from nexus_core.graph.model import GraphWrite


class ThreadDocument(BaseModel):
    """One stored document, reduced to the fields extraction reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: uuid.UUID
    org_id: uuid.UUID
    kind: DocumentKind
    external_id: str
    title: str | None = None
    body: str | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    acl: tuple[str, ...] = ()
    metadata: dict[str, object] = Field(default_factory=dict)
    identity_id: uuid.UUID | None = None
    author_person_id: uuid.UUID | None = None
    author_source: str | None = None
    author_external_id: str | None = None
    author_handle: str | None = None


class Conversation(BaseModel):
    """An issue, pull request, discussion, or Slack thread."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    org_id: uuid.UUID
    acl: tuple[str, ...] = ()
    documents: tuple[ThreadDocument, ...]


class KnownEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: uuid.UUID
    relation: EvidenceRelation


class KnownDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: uuid.UUID
    statement: str
    status: DecisionStatus
    evidence: tuple[KnownEvidence, ...] = ()


class NewPerson(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    person_id: uuid.UUID
    org_id: uuid.UUID
    identity_id: uuid.UUID
    display_name: str


class PlannedParticipant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    person_id: uuid.UUID
    role: ParticipantRole


class PlannedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: uuid.UUID
    document_id: uuid.UUID
    quote: str
    relation: EvidenceRelation


class PlannedDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: uuid.UUID
    org_id: uuid.UUID
    statement: str
    rationale: str | None
    status: DecisionStatus
    decided_at: datetime | None
    confidence: float
    create: bool
    participants: tuple[PlannedParticipant, ...] = ()
    evidence: tuple[PlannedEvidence, ...] = ()


class PlannedSupersession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: uuid.UUID
    superseded_by_id: uuid.UUID
    evidence: PlannedEvidence | None = None


class DecisionPlan(BaseModel):
    """Writes for one conversation. ``known`` is the org catalogue after those writes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    people: tuple[NewPerson, ...] = ()
    decisions: tuple[PlannedDecision, ...] = ()
    supersessions: tuple[PlannedSupersession, ...] = ()
    writes: tuple[GraphWrite, ...] = ()
    known: tuple[KnownDecision, ...] = ()

    def created(self) -> int:
        return sum(1 for item in self.decisions if item.create)

    def reused(self) -> int:
        return sum(1 for item in self.decisions if not item.create)

    def has_work(self) -> bool:
        return bool(self.people or self.decisions or self.supersessions or self.writes)


def empty_plan(known: tuple[KnownDecision, ...]) -> DecisionPlan:
    return DecisionPlan(known=known)
