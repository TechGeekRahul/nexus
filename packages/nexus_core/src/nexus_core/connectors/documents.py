"""Normalized documents yielded by every connector."""

import hashlib
import json
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nexus_core.db.enums import DocumentKind

SourceName = Literal["github", "slack", "jira"]


class SourceAuthor(BaseModel):
    """An author identity as the source system names it, before resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: SourceName
    external_id: str = Field(min_length=1)
    handle: str | None = None


class SourceDocument(BaseModel):
    """One source object, ready to upsert on ``(source_id, external_id)``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    external_id: str = Field(min_length=1)
    kind: DocumentKind
    title: str | None = None
    body: str | None = None
    url: str | None = None
    author: SourceAuthor | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    acl_principals: tuple[str, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_hash: str = Field(default="", init=False)

    @field_validator("created_at", "updated_at", "deleted_at")
    @classmethod
    def _require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("timestamp must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _fill_content_hash(self) -> Self:
        object.__setattr__(
            self,
            "content_hash",
            content_hash(kind=self.kind, title=self.title, body=self.body),
        )
        return self


class SyncedDocument(BaseModel):
    """A document plus the cursor to store after that document is committed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document: SourceDocument
    cursor: str = Field(min_length=1)


def content_hash(*, kind: DocumentKind, title: str | None, body: str | None) -> str:
    """Return a stable hash of the fields that change the embedded text."""
    encoded = json.dumps(
        {"body": body, "kind": kind.value, "title": title},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
