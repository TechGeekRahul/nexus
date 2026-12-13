"""Write a decision plan. Statements stay parameterized."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select
from sqlalchemy.sql.dml import Insert, Update

from nexus_core.db.enums import DecisionStatus
from nexus_core.db.models import Decision, DecisionEvidence, DecisionParticipant, Identity, Person
from nexus_core.extraction.models import (
    DecisionPlan,
    NewPerson,
    PlannedDecision,
    PlannedEvidence,
    PlannedSupersession,
)


def insert_people_statement(people: Sequence[NewPerson]) -> Insert:
    rows = [
        {"id": person.person_id, "org_id": person.org_id, "display_name": person.display_name}
        for person in people
    ]
    return pg_insert(Person).values(rows)


def attach_person_statement(person: NewPerson) -> Update:
    return (
        update(Identity)
        .where(Identity.id == person.identity_id, Identity.person_id.is_(None))
        .values(person_id=person.person_id)
    )


def insert_decision_statement(decision: PlannedDecision) -> Insert:
    return pg_insert(Decision).values(
        id=decision.decision_id,
        org_id=decision.org_id,
        statement=decision.statement,
        rationale=decision.rationale,
        status=decision.status,
        decided_at=decision.decided_at,
        confidence=decision.confidence,
    )


def insert_participants_statement(decision: PlannedDecision) -> Insert:
    rows = [
        {
            "decision_id": decision.decision_id,
            "person_id": participant.person_id,
            "role": participant.role,
            "org_id": decision.org_id,
        }
        for participant in decision.participants
    ]
    return (
        pg_insert(DecisionParticipant)
        .values(rows)
        .on_conflict_do_nothing(constraint="pk_decision_participants")
    )


def insert_evidence_statement(rows: Sequence[PlannedEvidence], org_id: uuid.UUID) -> Insert:
    payload = [
        {
            "org_id": org_id,
            "decision_id": item.decision_id,
            "document_id": item.document_id,
            "quote": item.quote,
            "relation": item.relation,
        }
        for item in rows
    ]
    return pg_insert(DecisionEvidence).values(payload)


def supersede_statement(item: PlannedSupersession) -> Update:
    return (
        update(Decision)
        .where(
            Decision.id == item.decision_id,
            Decision.status.in_((DecisionStatus.PROPOSED, DecisionStatus.ACCEPTED)),
        )
        .values(
            status=DecisionStatus.SUPERSEDED,
            superseded_by_id=item.superseded_by_id,
            updated_at=func.now(),
        )
    )


def decisions_for_org_statement(org_id: uuid.UUID) -> Select[Decision]:
    return select(Decision).where(Decision.org_id == org_id)


def evidence_for_decisions_statement(decision_ids: Sequence[uuid.UUID]) -> Select[DecisionEvidence]:
    return select(DecisionEvidence).where(DecisionEvidence.decision_id.in_(list(decision_ids)))


async def apply_decision_plan(session: AsyncSession, plan: DecisionPlan) -> None:
    """Insert new rows. The caller commits. Existing statements are left as they were."""
    if plan.people:
        await session.execute(insert_people_statement(plan.people))
        for person in plan.people:
            await session.execute(attach_person_statement(person))
    for decision in plan.decisions:
        if decision.create:
            await session.execute(insert_decision_statement(decision))
        if decision.participants:
            await session.execute(insert_participants_statement(decision))
        if decision.evidence:
            await session.execute(insert_evidence_statement(decision.evidence, decision.org_id))
    for item in plan.supersessions:
        await session.execute(supersede_statement(item))
        if item.evidence is not None:
            await session.execute(insert_evidence_statement((item.evidence,), _org_id(plan)))


def _org_id(plan: DecisionPlan) -> uuid.UUID:
    if plan.decisions:
        return plan.decisions[0].org_id
    if plan.people:
        return plan.people[0].org_id
    raise RuntimeError("decision plan is missing an org")
