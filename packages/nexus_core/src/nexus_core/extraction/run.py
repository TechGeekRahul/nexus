"""Candidate check, then structured extraction. One invalid reply skips that conversation."""

import uuid
from collections.abc import Callable

from nexus_core.extraction.models import Conversation, DecisionPlan, KnownDecision, empty_plan
from nexus_core.extraction.plan import plan_decisions
from nexus_core.extraction.schema import CandidateVerdict, ExtractionResult
from nexus_core.extraction.threads import TRANSCRIPT_CHARS, untrusted_block, visible_documents
from nexus_core.llm.complete import Completer


async def extract_conversation(
    conversation: Conversation,
    *,
    fast: Completer,
    smart: Completer,
    known: tuple[KnownDecision, ...],
    candidate_prompt: str,
    extract_prompt: str,
    ids: Callable[[], uuid.UUID] | None = None,
    limit: int = TRANSCRIPT_CHARS,
) -> DecisionPlan:
    """Run the two model steps. A quote that is not in the visible text is dropped."""
    visible = visible_documents(conversation.documents, limit=limit)
    if not any(document.title or document.body for document in visible):
        return empty_plan(known)
    scoped = conversation.model_copy(update={"documents": visible})
    block = untrusted_block(visible)
    try:
        verdict = await fast.complete(
            system=candidate_prompt,
            user=block,
            response_model=CandidateVerdict,
        )
    except ValueError:
        return empty_plan(known)
    if not isinstance(verdict, CandidateVerdict) or not verdict.contains_decision:
        return empty_plan(known)
    try:
        extracted = await smart.complete(
            system=extract_prompt,
            user=block,
            response_model=ExtractionResult,
        )
    except ValueError:
        return empty_plan(known)
    if not isinstance(extracted, ExtractionResult):
        return empty_plan(known)
    return plan_decisions(scoped, extracted, known, ids=ids)
