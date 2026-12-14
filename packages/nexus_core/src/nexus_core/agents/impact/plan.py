"""Rank graph neighbours and render a comment that does not copy the pull request."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from nexus_core.actions.targets import safe_github_repo
from nexus_core.graph.model import EdgeType, GraphNeighbor, GraphNode, NodeLabel

MAX_MODULES = 20
MAX_RELATED = 8
EMPTY_COMMENT = "NEXUS found no related decisions, issues, or incidents for this pull request."
_HEADER = "NEXUS found related history for this pull request."
_FOOTER = "Each line is a graph neighbour the caller can read."
_RANK = {
    NodeLabel.DECISION.value: 5,
    NodeLabel.INCIDENT.value: 4,
    NodeLabel.ISSUE.value: 3,
    NodeLabel.PULL_REQUEST.value: 2,
    NodeLabel.PERSON.value: 1,
    NodeLabel.SERVICE.value: 1,
}


class RelatedItem(BaseModel):
    """One neighbour that is allowed to appear in the comment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str
    key: str = Field(min_length=1, max_length=200)
    edge_type: str
    valid_from: datetime

    @field_validator("label")
    @classmethod
    def _label(cls, value: str) -> str:
        if value not in NodeLabel:
            raise ValueError("related label is invalid")
        return value

    @field_validator("edge_type")
    @classmethod
    def _edge(cls, value: str) -> str:
        if value not in EdgeType:
            raise ValueError("related edge is invalid")
        return value

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("related key is invalid")
        return value

    @field_validator("valid_from")
    @classmethod
    def _when(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("related time is invalid")
        return value


def focus_nodes(
    owner: str,
    repo: str,
    pull_number: int,
    paths: tuple[str, ...],
) -> tuple[GraphNode, ...]:
    """The repository, the pull request, and the files the diff names."""
    if not safe_github_repo(owner, repo) or pull_number < 1:
        raise ValueError("github pull request is invalid")
    repo_name = f"{owner}/{repo}"
    nodes = [
        GraphNode(label=NodeLabel.REPO, key=repo_name, name=repo_name),
        GraphNode(label=NodeLabel.PULL_REQUEST, key=f"{repo_name}/pull/{pull_number}"),
    ]
    for path in paths:
        module = _module_path(path)
        if module is None:
            continue
        nodes.append(GraphNode(label=NodeLabel.MODULE, key=f"{repo_name}/{module}", name=module))
        if len(nodes) >= MAX_MODULES + 2:
            break
    return tuple(nodes)


def rank_neighbours(
    neighbours: list[GraphNeighbor],
    *,
    skip: frozenset[tuple[str, str]],
    limit: int = MAX_RELATED,
) -> tuple[RelatedItem, ...]:
    """Keep decisions, incidents, issues, other pull requests, people, and services."""
    found: dict[tuple[str, str], RelatedItem] = {}
    scores: dict[tuple[str, str], int] = {}
    for neighbour in neighbours:
        item = _item(neighbour)
        if item is None:
            continue
        identity = (item.label, item.key)
        if identity in skip or item.label not in _RANK:
            continue
        score = _RANK[item.label]
        current = scores.get(identity)
        if current is None or score > current:
            found[identity] = item
            scores[identity] = score
    ordered = sorted(
        found.values(),
        key=lambda item: (-scores[(item.label, item.key)], item.key),
    )
    return tuple(ordered[:limit])


def render_comment(items: tuple[RelatedItem, ...]) -> str:
    """List ranked neighbours. Text from the pull request is not an argument."""
    if not items:
        return EMPTY_COMMENT
    lines = [_HEADER, ""]
    for item in items:
        lines.append(f"- {item.label} {item.key} via {item.edge_type}")
    lines.extend(["", _FOOTER])
    return "\n".join(lines)


def items_from_state(value: object) -> tuple[RelatedItem, ...]:
    """Drop a stored neighbour that no longer matches the schema."""
    if not isinstance(value, list):
        return ()
    found: list[RelatedItem] = []
    for item in value:
        try:
            found.append(RelatedItem.model_validate(item))
        except ValidationError:
            continue
    return tuple(found)


def _item(neighbour: GraphNeighbor) -> RelatedItem | None:
    if neighbour.label not in _RANK:
        return None
    if neighbour.valid_from.tzinfo is None or neighbour.valid_from.utcoffset() is None:
        return None
    try:
        return RelatedItem(
            label=neighbour.label,
            key=neighbour.key,
            edge_type=neighbour.edge_type,
            valid_from=neighbour.valid_from,
        )
    except ValidationError:
        return None


def _module_path(path: str) -> str | None:
    normalized = path.replace("\\", "/").strip()
    if not normalized or len(normalized) > 200 or normalized.startswith("/"):
        return None
    if any(ord(char) < 32 for char in normalized):
        return None
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return normalized
