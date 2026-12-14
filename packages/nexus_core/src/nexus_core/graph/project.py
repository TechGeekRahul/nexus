"""Turn one document into graph nodes and edges. The body is not stored."""

import re
import uuid
from datetime import datetime

from nexus_core.db.enums import DocumentKind
from nexus_core.graph.model import EdgeType, GraphEdge, GraphNode, GraphSource, NodeLabel

_ISSUE_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)\b")
_PULL_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)\b")
_REPO_PREFIX = "github:repo:"


def project_document(source: GraphSource) -> tuple[GraphNode, ...]:
    """Return the nodes this document establishes. Edges are built separately."""
    return tuple(_dedupe_nodes(_nodes(source)))


def project_edges(source: GraphSource, nodes: tuple[GraphNode, ...]) -> tuple[GraphEdge, ...]:
    """Return structural edges. A deleted document contributes none."""
    if source.deleted_at is not None:
        return ()
    return tuple(_dedupe_edges(_edges(source, nodes)))


def _nodes(source: GraphSource) -> list[GraphNode]:
    nodes: list[GraphNode] = []
    repo = _repo_node(source)
    if repo is not None:
        nodes.append(repo)
    person = _person_node(source)
    if person is not None:
        nodes.append(person)
    primary = _primary_node(source)
    if primary is not None:
        nodes.append(primary)
    parent = _parent_node(source)
    if parent is not None:
        nodes.append(parent)
    if source.deleted_at is None:
        nodes.extend(_reference_nodes(source))
    return nodes


def _edges(source: GraphSource, nodes: tuple[GraphNode, ...]) -> list[GraphEdge]:
    by_key = {(node.label, node.key): node for node in nodes}
    edges: list[GraphEdge] = []
    repo = _repo_node(source)
    primary = _primary_node(source)
    parent = _parent_node(source)
    person = _person_node(source)
    anchor = primary or parent
    if repo is not None and anchor is not None and anchor.label is not NodeLabel.REPO:
        edges.append(_edge(source, EdgeType.RELATES_TO, anchor, repo))
    if person is not None and source.kind is DocumentKind.PR_REVIEW and parent is not None:
        edges.append(_edge(source, EdgeType.REVIEWED, person, parent))
    elif person is not None and primary is not None:
        edges.append(_edge(source, EdgeType.AUTHORED, person, primary))
        if parent is not None and parent.key != primary.key:
            edges.append(_edge(source, EdgeType.DISCUSSED_IN, primary, parent))
    elif person is not None and parent is not None:
        edges.append(_edge(source, EdgeType.DISCUSSED_IN, person, parent))
    if anchor is not None:
        for target in _reference_nodes(source):
            stored = by_key.get((target.label, target.key), target)
            if stored.key == anchor.key and stored.label is anchor.label:
                continue
            edges.append(_edge(source, EdgeType.REFERENCES, anchor, stored))
    return edges


def _edge(
    source: GraphSource, edge_type: EdgeType, origin: GraphNode, target: GraphNode
) -> GraphEdge:
    return GraphEdge(
        type=edge_type,
        source=origin,
        target=target,
        valid_from=source.created_at,
        observed_at=source.updated_at,
        confidence=1.0,
        acl=source.acl,
    )


def _person_node(source: GraphSource) -> GraphNode | None:
    key = person_identity_key(source.author_source, source.author_external_id)
    if key is None:
        return None
    return GraphNode(
        label=NodeLabel.PERSON,
        key=key,
        name=person_display_name(source.author_handle),
        acl=source.acl,
    )


def _primary_node(source: GraphSource) -> GraphNode | None:
    repo = _repo_name(source)
    if source.kind is DocumentKind.ISSUE:
        return _numbered(NodeLabel.ISSUE, repo, "issue", source, "number")
    if source.kind is DocumentKind.PR:
        return _numbered(NodeLabel.PULL_REQUEST, repo, "pull", source, "number")
    if source.kind is DocumentKind.COMMIT:
        return _commit_node(source, repo)
    if source.kind is DocumentKind.DISCUSSION:
        return _numbered(NodeLabel.THREAD, repo, "discussion", source, "number")
    if source.kind in {DocumentKind.SLACK_MESSAGE, DocumentKind.SLACK_THREAD}:
        return _slack_node(source)
    if source.kind is DocumentKind.JIRA_TICKET:
        return GraphNode(
            label=NodeLabel.TICKET,
            key=f"jira:{source.external_id}",
            name=source.title,
            acl=source.acl,
        )
    return None


def _parent_node(source: GraphSource) -> GraphNode | None:
    """The issue, pull request, or thread a comment or reply belongs to."""
    repo = _repo_name(source)
    if source.kind is DocumentKind.ISSUE_COMMENT:
        return _numbered(NodeLabel.ISSUE, repo, "issue", source, "issue_number")
    if source.kind in {DocumentKind.PR_COMMENT, DocumentKind.PR_REVIEW}:
        return _numbered(NodeLabel.PULL_REQUEST, repo, "pull", source, "pull_number")
    if source.kind is DocumentKind.SLACK_MESSAGE:
        return _slack_parent(source)
    if source.kind is DocumentKind.JIRA_COMMENT:
        return _jira_parent(source)
    return None


def _numbered(
    label: NodeLabel,
    repo: str | None,
    kind: str,
    source: GraphSource,
    metadata_key: str,
) -> GraphNode | None:
    number = _metadata_number(source, metadata_key)
    if repo is None or number is None:
        return None
    owns_title = (
        (source.kind is DocumentKind.ISSUE and label is NodeLabel.ISSUE)
        or (source.kind is DocumentKind.PR and label is NodeLabel.PULL_REQUEST)
        or (source.kind is DocumentKind.DISCUSSION and label is NodeLabel.THREAD)
    )
    return GraphNode(
        label=label,
        key=f"{repo}/{kind}/{number}",
        name=source.title if owns_title else None,
        acl=source.acl,
    )


def _commit_node(source: GraphSource, repo: str | None) -> GraphNode | None:
    if repo is None or not source.external_id.startswith("commit:"):
        return None
    sha = source.external_id.removeprefix("commit:")
    if not _safe_token(sha):
        return None
    return GraphNode(
        label=NodeLabel.COMMIT, key=f"{repo}/commit/{sha}", name=source.title, acl=source.acl
    )


def _slack_node(source: GraphSource) -> GraphNode | None:
    parts = _slack_identity(source.external_id)
    if parts is None:
        return None
    return GraphNode(label=NodeLabel.THREAD, key=source.external_id, name=None, acl=source.acl)


def _slack_parent(source: GraphSource) -> GraphNode | None:
    parts = _slack_identity(source.external_id)
    if parts is None:
        return None
    channel, ts = parts
    thread_ts = source.metadata.get("thread_ts")
    if not isinstance(thread_ts, str) or thread_ts == ts:
        return None
    if not _slack_ts(thread_ts):
        return None
    return GraphNode(
        label=NodeLabel.THREAD,
        key=f"slack:{channel}:{thread_ts}",
        name=None,
        acl=source.acl,
    )


def _jira_parent(source: GraphSource) -> GraphNode | None:
    external_id = source.metadata.get("issue_external_id")
    if not isinstance(external_id, str) or not external_id.startswith("jira:"):
        return None
    issue_id = external_id.removeprefix("jira:")
    if not issue_id.isascii() or not issue_id.isdigit():
        return None
    return GraphNode(
        label=NodeLabel.TICKET,
        key=f"jira:{external_id}",
        name=None,
        acl=source.acl,
    )


def _reference_nodes(source: GraphSource) -> list[GraphNode]:
    if not source.body:
        return []
    found: list[GraphNode] = []
    for match in _ISSUE_URL.finditer(source.body):
        node = _url_node(source, match, NodeLabel.ISSUE, "issue")
        if node is not None:
            found.append(node)
    for match in _PULL_URL.finditer(source.body):
        node = _url_node(source, match, NodeLabel.PULL_REQUEST, "pull")
        if node is not None:
            found.append(node)
    return found


def _url_node(
    source: GraphSource,
    match: re.Match[str],
    label: NodeLabel,
    kind: str,
) -> GraphNode | None:
    repo = f"{match.group(1)}/{match.group(2)}"
    if not _safe_repo(repo):
        return None
    return GraphNode(
        label=label,
        key=f"{repo}/{kind}/{match.group(3)}",
        name=None,
        acl=source.acl,
    )


def _repo_node(source: GraphSource) -> GraphNode | None:
    name = _repo_name(source)
    if name is None:
        return None
    return GraphNode(label=NodeLabel.REPO, key=name, name=name, acl=source.acl)


def _repo_name(source: GraphSource) -> str | None:
    return repo_from_acl(source.acl)


def repo_from_acl(acl: tuple[str, ...]) -> str | None:
    """The first safe ``github:repo:owner/name`` principal."""
    for principal in acl:
        if not principal.startswith(_REPO_PREFIX):
            continue
        name = principal.removeprefix(_REPO_PREFIX)
        if _safe_repo(name):
            return name
    return None


def person_identity_key(source: str | None, external_id: str | None) -> str | None:
    """The person key shared by document projection and decision edges."""
    if not source or not external_id:
        return None
    if not _safe_token(source) or not _safe_identity(external_id):
        return None
    return f"{source}:{external_id}"


def person_display_name(handle: str | None) -> str | None:
    """A handle safe to show. An email is not copied into the name."""
    if handle and "@" not in handle:
        return handle
    return None


def _metadata_number(source: GraphSource, key: str) -> int | None:
    value = source.metadata.get(key)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _slack_identity(external_id: str) -> tuple[str, str] | None:
    if not external_id.startswith("slack:"):
        return None
    channel, separator, ts = external_id.removeprefix("slack:").partition(":")
    if not separator or not channel.isalnum() or not _slack_ts(ts):
        return None
    return channel, ts


def _slack_ts(value: str) -> bool:
    whole, separator, fraction = value.partition(".")
    if not whole.isascii() or not whole.isdigit():
        return False
    return not separator or (fraction.isascii() and fraction.isdigit())


def _safe_repo(name: str) -> bool:
    owner, separator, repo = name.partition("/")
    if not separator or "/" in repo:
        return False
    return _safe_token(owner) and _safe_token(repo)


def _safe_token(value: str) -> bool:
    if not value or not value.isascii():
        return False
    return value.replace(".", "").replace("_", "").replace("-", "").isalnum()


def _safe_identity(value: str) -> bool:
    if not value or "|" in value or not value.isascii():
        return False
    return all(ord(char) >= 32 for char in value)


def _dedupe_nodes(nodes: list[GraphNode]) -> list[GraphNode]:
    found: dict[tuple[NodeLabel, str], GraphNode] = {}
    for node in nodes:
        current = found.get((node.label, node.key))
        if current is None or (current.name is None and node.name is not None):
            found[(node.label, node.key)] = node
    return list(found.values())


def _dedupe_edges(edges: list[GraphEdge]) -> list[GraphEdge]:
    found: dict[tuple[EdgeType, str, str], GraphEdge] = {}
    for edge in edges:
        found[(edge.type, edge.source.key, edge.target.key)] = edge
    return list(found.values())


def evidence_id(document_id: uuid.UUID) -> str:
    return str(document_id)


def closed_at(source: GraphSource) -> datetime:
    return source.deleted_at or source.updated_at
