"""Models for the ask agent. Answers cite a source the caller was allowed to read."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nexus_core.graph.model import NodeLabel

INSUFFICIENT = "insufficient evidence"
_KEY_LIMIT = 200


class ToolName(StrEnum):
    HYBRID_SEARCH = "hybrid_search"
    GRAPH_QUERY = "graph_query"
    TEMPORAL_QUERY = "temporal_query"
    DECISION_LOOKUP = "decision_lookup"


class QueryClass(BaseModel):
    """Which tools to run, and the time or node the question names."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tools: tuple[ToolName, ...] = ()
    as_of: datetime | None = None
    focus_label: str | None = None
    focus_key: str | None = Field(default=None, max_length=_KEY_LIMIT)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return None
        return value

    @field_validator("focus_label")
    @classmethod
    def _label(cls, value: str | None) -> str | None:
        if value is None or value not in NodeLabel:
            return None
        return value

    @field_validator("focus_key")
    @classmethod
    def _key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped or any(ord(char) < 32 for char in stripped):
            return None
        return stripped


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1, max_length=500)
    source_id: str = Field(min_length=1, max_length=80)
    quote: str = Field(min_length=1, max_length=500)

    @field_validator("text", "quote", "source_id")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class AnswerDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sufficient: bool
    claims: tuple[Claim, ...] = ()


class Evidence(BaseModel):
    """A chunk or decision quote that may be cited."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    kind: str
    text: str
    url: str | None = None
    title: str | None = None


class AskCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    url: str | None = None
    quote: str


class AskResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    answer: str
    citations: tuple[AskCitation, ...] = ()
