"""Nodes and edges of the temporal graph."""

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from nexus_core.db.enums import DocumentKind


class NodeLabel(StrEnum):
    PERSON = "Person"
    REPO = "Repo"
    MODULE = "Module"
    PULL_REQUEST = "PullRequest"
    COMMIT = "Commit"
    ISSUE = "Issue"
    TICKET = "Ticket"
    THREAD = "Thread"
    DECISION = "Decision"
    INCIDENT = "Incident"
    SERVICE = "Service"


class EdgeType(StrEnum):
    AUTHORED = "AUTHORED"
    REVIEWED = "REVIEWED"
    MODIFIES = "MODIFIES"
    REFERENCES = "REFERENCES"
    DISCUSSED_IN = "DISCUSSED_IN"
    DECIDED = "DECIDED"
    SUPERSEDES = "SUPERSEDES"
    AFFECTS = "AFFECTS"
    CAUSED_BY = "CAUSED_BY"
    OWNS = "OWNS"
    RELATES_TO = "RELATES_TO"


class GraphSource(BaseModel):
    """One stored document, reduced to the fields the projection reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: uuid.UUID
    org_id: uuid.UUID
    kind: DocumentKind
    external_id: str
    title: str | None = None
    body: str | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    acl: tuple[str, ...] = ()
    metadata: dict[str, object] = Field(default_factory=dict)
    author_source: str | None = None
    author_external_id: str | None = None
    author_handle: str | None = None


class GraphNode(BaseModel):
    """A vertex addressed by org, label, and a stable key."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: NodeLabel
    key: str = Field(min_length=1)
    name: str | None = None
    acl: tuple[str, ...] = ()

    def node_id(self, org_id: uuid.UUID) -> str:
        return f"{org_id}|{self.label.value}|{self.key}"


class GraphEdge(BaseModel):
    """A fact that stays after it stops being true. ``valid_to`` closes it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: EdgeType
    source: GraphNode
    target: GraphNode
    valid_from: datetime
    observed_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    acl: tuple[str, ...] = ()

    def edge_id(self, org_id: uuid.UUID) -> str:
        source = self.source.node_id(org_id)
        target = self.target.node_id(org_id)
        return f"{org_id}|{self.type.value}|{source}|{target}"


class GraphWrite(BaseModel):
    """One parameterized statement. Labels in the text come from the enums."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cypher: str = Field(min_length=1)
    parameters: dict[str, object]


class GraphNeighbor(BaseModel):
    """One node reachable from a start node at a point in time."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str
    key: str
    edge_type: str
    outgoing: bool
    valid_from: datetime
    valid_to: datetime | None = None
