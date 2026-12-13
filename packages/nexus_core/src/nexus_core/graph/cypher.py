"""Parameterized Cypher. Labels and relationship types are the enums, never document text."""

import uuid
from datetime import datetime

from nexus_core.graph.model import (
    EdgeType,
    GraphEdge,
    GraphNeighbor,
    GraphNode,
    GraphSource,
    GraphWrite,
    NodeLabel,
)
from nexus_core.graph.project import closed_at, evidence_id, project_document, project_edges

_NODE_MERGE = (
    "MERGE (n:{label} {{node_id: $node_id}}) "
    "SET n.org_id = $org_id, n.key = $key, "
    "n.name = coalesce($name, n.name), n.acl_principals = $acl_principals"
)
_EDGE_MERGE = (
    "MATCH (a:{source_label} {{node_id: $source_id}}) "
    "MATCH (b:{target_label} {{node_id: $target_id}}) "
    "MERGE (a)-[e:{edge_type} {{edge_id: $edge_id}}]->(b) "
    "ON CREATE SET e.org_id = $org_id, e.valid_from = $valid_from, e.valid_to = NULL, "
    "e.observed_at = $observed_at, e.evidence_doc_ids = [$evidence_doc_id], "
    "e.confidence = $confidence, e.acl_principals = $acl_principals "
    "ON MATCH SET e.observed_at = $observed_at, e.valid_to = NULL, "
    "e.confidence = $confidence, e.acl_principals = $acl_principals, "
    "e.evidence_doc_ids = CASE "
    "WHEN $evidence_doc_id IN coalesce(e.evidence_doc_ids, []) THEN e.evidence_doc_ids "
    "ELSE coalesce(e.evidence_doc_ids, []) + [$evidence_doc_id] END"
)
_RETRACT = (
    "MATCH ()-[e]->() "
    "WHERE e.org_id = $org_id AND $evidence_doc_id IN coalesce(e.evidence_doc_ids, []) "
    f"AND NOT '{NodeLabel.DECISION.value}' IN labels(startNode(e)) "
    f"AND NOT '{NodeLabel.DECISION.value}' IN labels(endNode(e)) "
    "SET e.evidence_doc_ids = [doc_id IN e.evidence_doc_ids WHERE doc_id <> $evidence_doc_id] "
    "WITH e "
    "WHERE size(e.evidence_doc_ids) = 0 AND e.valid_to IS NULL "
    "SET e.valid_to = $valid_to, e.observed_at = $observed_at"
)
_NEIGHBOURHOOD = (
    "MATCH (start {node_id: $node_id, org_id: $org_id}) "
    "MATCH (start)-[e]-(other) "
    "WHERE e.org_id = $org_id "
    "AND e.valid_from <= $as_of "
    "AND (e.valid_to IS NULL OR e.valid_to > $as_of) "
    "AND any(principal IN coalesce(e.acl_principals, []) WHERE principal IN $principals) "
    "RETURN type(e) AS edge_type, other.key AS key, head(labels(other)) AS label, "
    "e.valid_from AS valid_from, e.valid_to AS valid_to, startNode(e) = start AS outgoing"
)
_CONSTRAINT = "CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.node_id IS UNIQUE"


def writes_for(source: GraphSource) -> tuple[GraphWrite, ...]:
    """Retract this document's evidence, then write the facts it still supports."""
    document = evidence_id(source.document_id)
    statements: list[GraphWrite] = [
        GraphWrite(
            cypher=_RETRACT,
            parameters={
                "org_id": str(source.org_id),
                "evidence_doc_id": document,
                "valid_to": closed_at(source),
                "observed_at": source.updated_at,
            },
        )
    ]
    if source.deleted_at is not None:
        return tuple(statements)
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    statements.extend(_node_write(source.org_id, node) for node in nodes)
    statements.extend(_edge_write(source.org_id, document, edge) for edge in edges)
    return tuple(statements)


def constraint_statements() -> tuple[GraphWrite, ...]:
    """Uniqueness constraints. Community Neo4j can enforce a single property."""
    return tuple(
        GraphWrite(
            cypher=_CONSTRAINT.format(name=f"{label.value.lower()}_node_id", label=label.value),
            parameters={},
        )
        for label in NodeLabel
    )


def neighbourhood_statement(
    *,
    org_id: uuid.UUID,
    node: GraphNode,
    as_of: datetime,
    principals: tuple[str, ...],
) -> GraphWrite | None:
    """A temporal neighbourhood, or None when the caller has no principals."""
    if not principals:
        return None
    return GraphWrite(
        cypher=_NEIGHBOURHOOD,
        parameters={
            "org_id": str(org_id),
            "node_id": node.node_id(org_id),
            "as_of": as_of,
            "principals": list(principals),
        },
    )


def merge_statements(
    org_id: uuid.UUID,
    evidence_doc_id: str,
    nodes: tuple[GraphNode, ...],
    edges: tuple[GraphEdge, ...],
) -> tuple[GraphWrite, ...]:
    """Merge nodes and edges. The caller chooses which facts to assert."""
    statements = [_node_write(org_id, node) for node in nodes]
    statements.extend(_edge_write(org_id, evidence_doc_id, edge) for edge in edges)
    return tuple(statements)


def neighbors_from_rows(rows: list[dict[str, object]]) -> list[GraphNeighbor]:
    """Read the neighbourhood columns. A malformed row is rejected."""
    return [_neighbor(row) for row in rows]


def _node_write(org_id: uuid.UUID, node: GraphNode) -> GraphWrite:
    return GraphWrite(
        cypher=_NODE_MERGE.format(label=_label(node.label)),
        parameters={
            "node_id": node.node_id(org_id),
            "org_id": str(org_id),
            "key": node.key,
            "name": node.name,
            "acl_principals": list(node.acl),
        },
    )


def _edge_write(org_id: uuid.UUID, document_id: str, edge: GraphEdge) -> GraphWrite:
    return GraphWrite(
        cypher=_EDGE_MERGE.format(
            source_label=_label(edge.source.label),
            target_label=_label(edge.target.label),
            edge_type=_relationship(edge.type),
        ),
        parameters={
            "source_id": edge.source.node_id(org_id),
            "target_id": edge.target.node_id(org_id),
            "edge_id": edge.edge_id(org_id),
            "org_id": str(org_id),
            "valid_from": edge.valid_from,
            "observed_at": edge.observed_at,
            "evidence_doc_id": document_id,
            "confidence": edge.confidence,
            "acl_principals": list(edge.acl),
        },
    )


def _label(label: NodeLabel) -> str:
    if label not in NodeLabel:
        raise ValueError("graph label is invalid")
    return label.value


def _relationship(edge_type: EdgeType) -> str:
    if edge_type not in EdgeType:
        raise ValueError("graph edge type is invalid")
    return edge_type.value


def _neighbor(row: dict[str, object]) -> GraphNeighbor:
    label = row.get("label")
    key = row.get("key")
    edge_type = row.get("edge_type")
    outgoing = row.get("outgoing")
    valid_from = _moment(row.get("valid_from"))
    valid_to = _moment(row.get("valid_to")) if row.get("valid_to") is not None else None
    if not isinstance(label, str) or not isinstance(key, str) or not isinstance(edge_type, str):
        raise ValueError("graph neighbourhood row is invalid")
    if valid_from is None or not isinstance(outgoing, bool):
        raise ValueError("graph neighbourhood row is invalid")
    return GraphNeighbor(
        label=label,
        key=key,
        edge_type=edge_type,
        outgoing=outgoing,
        valid_from=valid_from,
        valid_to=valid_to,
    )


def _moment(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    to_native = getattr(value, "to_native", None)
    if not callable(to_native):
        return None
    native = to_native()
    if isinstance(native, datetime):
        return native
    return None
