"""Build an incident timeline. The job returns counts, not document text."""

import uuid
from datetime import datetime, timedelta
from typing import Any

import structlog
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.agents.incident import IncidentDeps, IncidentRequest, investigate
from nexus_core.config import Settings
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.llm import build_completer
from nexus_core.llm.complete import INCIDENT_PROMPT, load_prompt
from nexus_core.retrieval.timeline import TimelineEvent, load_timeline

log = structlog.get_logger()


async def incident_timeline(
    ctx: dict[str, Any],
    org_id: str,
    start: str,
    end: str,
    keyword: str = "",
    service: str = "",
    principals: list[str] | None = None,
) -> dict[str, int]:
    """Count events and grounded hypotheses. An empty ACL does not query."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    window = _window(start, end)
    if not isinstance(keyword, str) or not isinstance(service, str):
        raise RuntimeError("keyword is invalid")
    allowed = _principals(principals)
    org_uuid = _org_id(org_id)
    request = _request(org_uuid, allowed, window, keyword, service)
    if not allowed:
        return {"events": 0, "hypotheses": 0}
    engine = create_db_engine(settings.database_url)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            result = await investigate(
                request,
                IncidentDeps(
                    reader=_SessionTimeline(session),
                    smart=build_completer(settings, tier="smart"),
                    prompt=load_prompt(INCIDENT_PROMPT),
                    gate=_NoTicket(),
                    poster=_NoTicket(),
                ),
            )
        log.info(
            "incident_timeline_finished",
            org_id=str(org_uuid),
            events=result.event_count,
            hypotheses=result.hypothesis_count,
        )
        return {"events": result.event_count, "hypotheses": result.hypothesis_count}
    finally:
        await engine.dispose()


def _window(start: str, end: str) -> tuple[datetime, datetime]:
    parsed = (_moment(start), _moment(end))
    if parsed[0] >= parsed[1] or parsed[1] - parsed[0] > timedelta(days=14):
        raise RuntimeError("window is invalid")
    return parsed


def _moment(value: str) -> datetime:
    if not isinstance(value, str):
        raise RuntimeError("window is invalid")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise RuntimeError("window is invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RuntimeError("window is invalid")
    return parsed


def _principals(values: list[str] | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
        raise RuntimeError("principals are invalid")
    return tuple(dict.fromkeys(item.strip() for item in values if item.strip()))


def _request(
    org_id: uuid.UUID,
    principals: tuple[str, ...],
    window: tuple[datetime, datetime],
    keyword: str,
    service: str,
) -> IncidentRequest:
    try:
        return IncidentRequest(
            org_id=org_id,
            principals=principals,
            start=window[0],
            end=window[1],
            keyword=keyword,
            service=service,
        )
    except ValidationError:
        raise RuntimeError("incident request is invalid") from None


def _org_id(org_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(org_id)
    except ValueError:
        raise RuntimeError("org id is not a uuid") from None


class _SessionTimeline:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load(
        self,
        *,
        org_id: uuid.UUID,
        principals: tuple[str, ...],
        start: datetime,
        end: datetime,
        keyword: str,
    ) -> list[TimelineEvent]:
        return await load_timeline(
            self._session,
            org_id=org_id,
            principals=principals,
            start=start,
            end=end,
            keyword=keyword,
        )


class _NoTicket:
    """The job does not open an issue. Approval stays on the library entry."""

    async def post(self, *, owner: str, repo: str, title: str, body: str) -> None:
        raise RuntimeError("incident ticket was not requested")

    async def propose(
        self,
        *,
        org_id: uuid.UUID,
        target: str,
        payload: dict[str, object],
        actor: str,
        trace_id: str | None,
        action_type: str = "",
    ) -> uuid.UUID:
        raise RuntimeError("incident ticket was not requested")

    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None:
        raise RuntimeError("incident ticket was not requested")

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None:
        raise RuntimeError("incident ticket was not requested")

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None:
        raise RuntimeError("incident ticket was not requested")
