"""Readers and posters the incident timeline closes over."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from nexus_core.actions.targets import GITHUB_PR_COMMENT
from nexus_core.llm.complete import Completer
from nexus_core.retrieval.timeline import TimelineEvent


class TimelineReader(Protocol):
    async def load(
        self,
        *,
        org_id: uuid.UUID,
        principals: tuple[str, ...],
        start: datetime,
        end: datetime,
        keyword: str,
    ) -> list[TimelineEvent]: ...


class IssuePoster(Protocol):
    async def post(self, *, owner: str, repo: str, title: str, body: str) -> None: ...


class TicketGate(Protocol):
    async def propose(
        self,
        *,
        org_id: uuid.UUID,
        target: str,
        payload: dict[str, object],
        actor: str,
        trace_id: str | None,
        action_type: str = GITHUB_PR_COMMENT,
    ) -> uuid.UUID: ...

    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None: ...


@dataclass
class IncidentDeps:
    """One timeline. The poster is not called unless a ticket is approved."""

    reader: TimelineReader
    smart: Completer
    prompt: str
    gate: TicketGate
    poster: IssuePoster
