"""Structured output for decision extraction. The model does not return free text."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nexus_core.db.enums import DecisionStatus, ParticipantRole


class ExtractedParticipant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    handle: str = Field(min_length=1, max_length=80)
    role: ParticipantRole

    @field_validator("handle")
    @classmethod
    def _handle(cls, value: str) -> str:
        return value.strip()


class ExtractedDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    statement: str = Field(min_length=1, max_length=1000)
    rationale: str | None = Field(default=None, max_length=2000)
    status: DecisionStatus
    decided_at: datetime | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    quote: str = Field(min_length=1, max_length=500)
    participants: tuple[ExtractedParticipant, ...] = ()
    supersedes_statement: str | None = Field(default=None, max_length=1000)

    @field_validator("statement", "quote")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("rationale", "supersedes_statement")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("decided_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return None
        return value


class CandidateVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contains_decision: bool


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decisions: tuple[ExtractedDecision, ...] = ()
