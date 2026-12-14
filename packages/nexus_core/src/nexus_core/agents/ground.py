"""Choose tools and accept an answer only when every quote is in the evidence."""

from collections.abc import Sequence
from datetime import datetime

from nexus_core.agents.schema import (
    AnswerDraft,
    AskCitation,
    Evidence,
    QueryClass,
    ToolName,
)
from nexus_core.graph.model import NodeLabel
from nexus_core.guardrails.fence import fenced_data
from nexus_core.guardrails.output import follows_untrusted_instruction

_DEFAULT_TOOLS = (ToolName.HYBRID_SEARCH, ToolName.DECISION_LOOKUP)


def plan_tools(classified: QueryClass | None, *, broadened: bool) -> QueryClass:
    """A failed check runs every tool and drops the time filter."""
    label, key = _focus(classified)
    if broadened:
        return QueryClass(tools=tuple(ToolName), as_of=None, focus_label=label, focus_key=key)
    chosen = classified.tools if classified is not None and classified.tools else _DEFAULT_TOOLS
    tools = tuple(dict.fromkeys(chosen))
    as_of = classified.as_of if classified is not None else None
    if as_of is not None and ToolName.TEMPORAL_QUERY not in tools:
        tools = (*tools, ToolName.TEMPORAL_QUERY)
    return QueryClass(tools=tools, as_of=as_of, focus_label=label, focus_key=key)


def evidence_block(items: Sequence[Evidence], hints: Sequence[str]) -> str:
    """Wrap retrieved text so the model treats it as data."""
    parts = [f"[source {item.source_id}]\n{item.text}" for item in items]
    body = "\n\n".join(parts)
    if hints:
        body = f"{body}\n\nGraph structure, not a source:\n" + "\n".join(hints)
    return fenced_data(body)


def grounded_answer(
    draft: AnswerDraft,
    evidence: Sequence[Evidence],
) -> tuple[str, tuple[AskCitation, ...]] | None:
    """Return the answer when every claim quotes a retrieved source."""
    if not draft.sufficient or not draft.claims:
        return None
    by_id = {item.source_id: item for item in evidence}
    sentences: list[str] = []
    citations: list[AskCitation] = []
    seen: set[tuple[str, str]] = set()
    for claim in draft.claims:
        item = by_id.get(claim.source_id)
        quote = claim.quote.strip()
        if item is None or not quote or quote not in item.text:
            return None
        text = claim.text.strip()
        if not text or follows_untrusted_instruction(text, quote):
            return None
        sentences.append(text)
        key = (claim.source_id, quote)
        if key in seen:
            continue
        seen.add(key)
        citations.append(AskCitation(source_id=claim.source_id, url=item.url, quote=quote))
    answer = " ".join(sentences).strip()
    if not answer:
        return None
    return answer, tuple(citations)


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def parse_tools(values: object) -> tuple[ToolName, ...]:
    if not isinstance(values, list):
        return ()
    found: list[ToolName] = []
    for value in values:
        if not isinstance(value, str):
            continue
        try:
            found.append(ToolName(value))
        except ValueError:
            continue
    return tuple(dict.fromkeys(found))


def _focus(classified: QueryClass | None) -> tuple[str | None, str | None]:
    if classified is None or classified.focus_label is None or classified.focus_key is None:
        return None, None
    if classified.focus_label not in NodeLabel:
        return None, None
    return classified.focus_label, classified.focus_key
