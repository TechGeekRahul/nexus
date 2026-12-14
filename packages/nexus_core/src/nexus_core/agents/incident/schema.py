"""Request and result for one incident timeline."""

import uuid
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nexus_core.actions.targets import safe_github_repo

MAX_WINDOW = timedelta(days=14)
IncidentStatus = Literal["reported", "pending_approval", "rejected", "executed", "failed"]


class IncidentRequest(BaseModel):
    """A window, and an optional repository for an approval-gated issue."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    org_id: uuid.UUID
    principals: tuple[str, ...]
    start: datetime
    end: datetime
    keyword: str = ""
    service: str = ""
    owner: str = ""
    repo: str = ""
    actor: str = "reviewer"

    @field_validator("keyword", "service", "actor")
    @classmethod
    def _plain(cls, value: str) -> str:
        if len(value) > 200 or any(ord(char) < 32 for char in value):
            raise ValueError("incident query is invalid")
        return value.strip()

    @model_validator(mode="after")
    def _window(self) -> "IncidentRequest":
        start, end = self.start, self.end
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("window is invalid")
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError("window is invalid")
        if start >= end or end - start > MAX_WINDOW:
            raise ValueError("window is invalid")
        if bool(self.owner) != bool(self.repo):
            raise ValueError("github repository is invalid")
        if self.owner and not safe_github_repo(self.owner, self.repo):
            raise ValueError("github repository is invalid")
        return self


class CitedQuote(BaseModel):
    """A quote the model claims was copied from one event."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str
    quote: str = Field(min_length=8, max_length=500)


class HypothesisDraft(BaseModel):
    """One hypothesis before its quotes are checked."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    statement: str = Field(min_length=8, max_length=500)
    supporting_quotes: tuple[CitedQuote, ...] = ()
    contradicting_quotes: tuple[CitedQuote, ...] = ()


class HypothesisSet(BaseModel):
    """The structured model response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hypotheses: tuple[HypothesisDraft, ...] = ()


class GroundedQuote(BaseModel):
    """A quote that occurs in an event the caller was allowed to read."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str
    quote: str
    url: str | None = None


class GroundedHypothesis(BaseModel):
    """A hypothesis with at least one supporting quote."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    statement: str
    supporting: tuple[GroundedQuote, ...]
    contradicting: tuple[GroundedQuote, ...]


class IncidentResult(BaseModel):
    """The report, and the approval state when a ticket was requested."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: IncidentStatus
    report: str
    event_count: int
    hypothesis_count: int
    action_id: uuid.UUID | None = None
    thread_id: str = ""
    posted: bool = False
