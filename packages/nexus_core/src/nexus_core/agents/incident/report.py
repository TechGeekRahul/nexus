"""Order events and keep a hypothesis only when its quotes were copied."""

from nexus_core.agents.incident.schema import (
    CitedQuote,
    GroundedHypothesis,
    GroundedQuote,
    HypothesisSet,
)
from nexus_core.agents.schema import INSUFFICIENT
from nexus_core.guardrails.fence import fenced_data
from nexus_core.guardrails.output import follows_untrusted_instruction
from nexus_core.retrieval.timeline import TimelineEvent

MAX_HYPOTHESES = 4


def search_text(keyword: str, service: str) -> str:
    """The full-text query. It is not copied into the report."""
    parts = [part.strip() for part in (keyword, service) if part.strip()]
    return " ".join(parts)[:400]


def evidence_block(events: list[TimelineEvent]) -> str:
    """Wrap event text so the model treats it as data."""
    chunks: list[str] = []
    for event in events:
        stamp = event.created_at.isoformat()
        chunks.append(f"[{event.document_id}]\n{event.kind} {stamp}\n{event.text}")
    body = "\n\n".join(chunks)
    return fenced_data(body, preface="Events:")


def ground_hypotheses(
    drafts: HypothesisSet,
    events: list[TimelineEvent],
) -> tuple[GroundedHypothesis, ...]:
    """Drop a hypothesis whose supporting quotes are not in the events."""
    by_id = {str(event.document_id): event for event in events}
    found: list[GroundedHypothesis] = []
    for draft in drafts.hypotheses:
        if len(found) >= MAX_HYPOTHESES:
            break
        supporting = _quotes(draft.supporting_quotes, by_id)
        if not supporting or not _statement(draft.statement):
            continue
        quotes = tuple(item.quote for item in supporting)
        if follows_untrusted_instruction(draft.statement, *quotes):
            continue
        found.append(
            GroundedHypothesis(
                statement=draft.statement.strip(),
                supporting=supporting,
                contradicting=_quotes(draft.contradicting_quotes, by_id),
            )
        )
    return tuple(found)


def render_report(events: list[TimelineEvent], hypotheses: tuple[GroundedHypothesis, ...]) -> str:
    """Render the timeline. The search text is not an argument."""
    if not events:
        return INSUFFICIENT
    lines = ["Timeline", ""]
    for event in events:
        title = " ".join(event.title.split())[:120] or event.kind
        lines.append(f"- {event.created_at.isoformat()} {event.kind} {title}")
    if not hypotheses:
        lines.extend(["", "No hypothesis is supported by a copied quote."])
        return "\n".join(lines)
    lines.extend(["", "Hypotheses", ""])
    for item in hypotheses:
        lines.append(f"- {item.statement}")
        for quote in item.supporting:
            lines.append(f"  supports: {quote.quote}")
        for quote in item.contradicting:
            lines.append(f"  contradicts: {quote.quote}")
    return "\n".join(lines)


def _quotes(
    quotes: tuple[CitedQuote, ...],
    events: dict[str, TimelineEvent],
) -> tuple[GroundedQuote, ...]:
    found: list[GroundedQuote] = []
    seen: set[tuple[str, str]] = set()
    for item in quotes:
        event = events.get(item.document_id)
        quote = item.quote.strip()
        if event is None or len(quote) < 8 or quote not in event.text:
            continue
        identity = (item.document_id, quote)
        if identity in seen:
            continue
        seen.add(identity)
        found.append(GroundedQuote(document_id=item.document_id, quote=quote, url=event.url))
    return tuple(found)


def _statement(value: str) -> bool:
    cleaned = value.strip()
    return len(cleaned) >= 8 and all(ord(char) >= 32 for char in cleaned)
