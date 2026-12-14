"""Request and result for one change-impact review."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ChangeStatus = Literal["pending_approval", "rejected", "executed", "failed"]


class ChangeRequest(BaseModel):
    """The pull request to review. Its title and body are not fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    org_id: uuid.UUID
    principals: tuple[str, ...]
    owner: str
    repo: str
    pull_number: int = Field(ge=1)
    paths: tuple[str, ...] = ()
    actor: str = "reviewer"
    trace_id: str | None = None


class ChangeResult(BaseModel):
    """What the review is waiting on, or how the approval ended."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ChangeStatus
    action_id: uuid.UUID | None
    thread_id: str
    body: str
    posted: bool
