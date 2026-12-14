"""Projection and Cypher for the temporal graph. No database."""

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from nexus_core.db.enums import DocumentKind
from nexus_core.graph.cypher import (
    constraint_statements,
    neighbors_from_rows,
    neighbourhood_statement,
    writes_for,
)
from nexus_core.graph.model import (
    EdgeType,
    GraphEdge,
    GraphNode,
    GraphSource,
    GraphWrite,
    NodeLabel,
)
from nexus_core.graph.project import project_document, project_edges
from nexus_core.graph.store import read_neighbours

ORG = uuid.UUID(int=1)
DOC = uuid.UUID(int=2)
WHEN = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 13, 13, 0, tzinfo=UTC)
REPO = "github:repo:acme/billing"


def test_issue_projects_author_repo_and_issue() -> None:
    source = _source(
        kind=DocumentKind.ISSUE,
        title="Retry policy",
        metadata={"number": 4},
        author_handle="ada",
    )
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    issue = _node(nodes, NodeLabel.ISSUE)
    person = _node(nodes, NodeLabel.PERSON)
    assert issue.key == "acme/billing/issue/4"
    assert issue.name == "Retry policy"
    assert person.name == "ada"
    assert person.key == "github:7"
    assert _types(edges) == {EdgeType.AUTHORED, EdgeType.RELATES_TO}
    assert person.node_id(ORG) == f"{ORG}|Person|github:7"
    authored = next(edge for edge in edges if edge.type is EdgeType.AUTHORED)
    assert authored.edge_id(ORG) == f"{ORG}|AUTHORED|{person.node_id(ORG)}|{issue.node_id(ORG)}"


def test_email_author_is_not_copied_into_the_name() -> None:
    source = _source(
        kind=DocumentKind.COMMIT,
        external_id="commit:abc123",
        title="fix retry",
        author_external_id="ada@example.com",
        author_handle=None,
    )
    person = _node(project_document(source), NodeLabel.PERSON)
    assert person.name is None
    assert person.key == "github:ada@example.com"


def test_review_is_reviewed_not_authored() -> None:
    source = _source(
        kind=DocumentKind.PR_REVIEW,
        external_id="pr_review:9",
        metadata={"pull_number": 8},
        author_handle="ada",
    )
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    assert _types(edges) == {EdgeType.REVIEWED, EdgeType.RELATES_TO}
    assert EdgeType.AUTHORED not in _types(edges)
    assert _node(nodes, NodeLabel.PULL_REQUEST).key == "acme/billing/pull/8"


def test_issue_comment_discusses_the_parent_without_replacing_its_name() -> None:
    source = _source(
        kind=DocumentKind.ISSUE_COMMENT,
        external_id="issue_comment:3",
        title="a comment title",
        metadata={"issue_number": 4},
        author_handle="ada",
    )
    nodes = project_document(source)
    parent = _node(nodes, NodeLabel.ISSUE)
    assert parent.name is None
    assert parent.key == "acme/billing/issue/4"
    assert _types(project_edges(source, nodes)) == {EdgeType.DISCUSSED_IN, EdgeType.RELATES_TO}


def test_slack_reply_is_authored_and_discussed_in_the_parent_thread() -> None:
    source = _source(
        kind=DocumentKind.SLACK_MESSAGE,
        external_id="slack:C123:1700000000.000200",
        acl=("slack:channel:C123",),
        metadata={"channel": "C123", "thread_ts": "1700000000.000100"},
        author_source="slack",
        author_external_id="U123",
        author_handle="ada",
    )
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    keys = {node.key for node in nodes if node.label is NodeLabel.THREAD}
    assert keys == {"slack:C123:1700000000.000200", "slack:C123:1700000000.000100"}
    assert EdgeType.AUTHORED in _types(edges)
    discussed = next(edge for edge in edges if edge.type is EdgeType.DISCUSSED_IN)
    assert discussed.source.key == "slack:C123:1700000000.000200"
    assert discussed.target.key == "slack:C123:1700000000.000100"


def test_a_jira_comment_discusses_its_ticket() -> None:
    ticket = _source(
        kind=DocumentKind.JIRA_TICKET,
        external_id="jira:10001",
        acl=("jira:project:BILL",),
        author_source="jira",
        author_external_id="abc",
        author_handle="ada",
        title="Retry cap",
    )
    comment = _source(
        kind=DocumentKind.JIRA_COMMENT,
        external_id="jira_comment:20002",
        acl=("jira:project:BILL",),
        metadata={"issue_external_id": "jira:10001"},
        author_source="jira",
        author_external_id="abc",
        author_handle="ada",
    )
    assert _node(project_document(ticket), NodeLabel.TICKET).key == "jira:jira:10001"
    edges = project_edges(comment, project_document(comment))
    discussed = next(edge for edge in edges if edge.type is EdgeType.DISCUSSED_IN)
    assert discussed.target.key == "jira:jira:10001"


def test_explicit_pull_url_is_a_reference_and_a_bare_number_is_not() -> None:
    source = _source(
        kind=DocumentKind.ISSUE,
        metadata={"number": 4},
        body="see #123 and https://github.com/acme/billing/pull/9",
    )
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    keys = {node.key for node in nodes}
    assert "acme/billing/pull/9" in keys
    assert "acme/billing/issue/123" not in keys
    reference = next(edge for edge in edges if edge.type is EdgeType.REFERENCES)
    assert reference.target.key == "acme/billing/pull/9"
    assert reference.source.key == "acme/billing/issue/4"


def test_a_document_does_not_reference_itself() -> None:
    source = _source(
        kind=DocumentKind.ISSUE,
        metadata={"number": 4},
        body="https://github.com/acme/billing/issues/4",
    )
    edges = project_edges(source, project_document(source))
    assert EdgeType.REFERENCES not in _types(edges)


def test_deleted_document_retracts_and_does_not_write_facts() -> None:
    source = _source(
        kind=DocumentKind.ISSUE,
        metadata={"number": 4},
        body="UNIQUEBODY",
        deleted_at=LATER,
    )
    assert project_edges(source, project_document(source)) == ()
    writes = writes_for(source)
    assert len(writes) == 1
    assert "valid_to" in writes[0].cypher
    assert "Decision" in writes[0].cypher
    assert "UNIQUEBODY" not in _serialized(writes)


def test_document_text_is_a_parameter_and_never_part_of_the_query() -> None:
    title = "MATCH (n) DETACH DELETE n"
    source = _source(
        kind=DocumentKind.ISSUE, title=title, metadata={"number": 4}, body="UNIQUEBODY"
    )
    writes = writes_for(source)
    cypher = "\n".join(item.cypher for item in writes)
    assert "DETACH DELETE" not in cypher
    assert "UNIQUEBODY" not in cypher
    assert "UNIQUEBODY" not in _serialized(writes)
    assert any(item.parameters.get("name") == title for item in writes)


def test_neighbourhood_filters_time_org_and_acl() -> None:
    node = GraphNode(label=NodeLabel.ISSUE, key="acme/billing/issue/4")
    statement = neighbourhood_statement(org_id=ORG, node=node, as_of=WHEN, principals=(REPO,))
    assert statement is not None
    assert "valid_to" in statement.cypher
    assert "org_id" in statement.cypher
    assert "acl_principals" in statement.cypher
    assert statement.parameters["principals"] == [REPO]


async def test_empty_principals_do_not_query() -> None:
    node = GraphNode(label=NodeLabel.ISSUE, key="acme/billing/issue/4")
    statement = neighbourhood_statement(org_id=ORG, node=node, as_of=WHEN, principals=())
    executor = _Recording()
    assert statement is None
    assert await read_neighbours(executor, statement) == []
    assert executor.reads == 0


def test_neighbourhood_rows_accept_driver_datetimes() -> None:
    class Native:
        def to_native(self) -> datetime:
            return WHEN

    rows = neighbors_from_rows(
        [
            {
                "label": "Issue",
                "key": "acme/billing/issue/4",
                "edge_type": "RELATES_TO",
                "outgoing": True,
                "valid_from": Native(),
                "valid_to": None,
            }
        ]
    )
    assert rows[0].valid_from == WHEN
    assert rows[0].valid_to is None


def test_a_malformed_neighbourhood_row_is_rejected() -> None:
    with pytest.raises(ValueError, match="neighbourhood"):
        neighbors_from_rows([{"label": "Issue", "key": "x", "edge_type": "RELATES_TO"}])


def test_constraints_cover_every_label_and_are_idempotent() -> None:
    writes = constraint_statements()
    cypher = "\n".join(item.cypher for item in writes)
    assert len(writes) == len(NodeLabel)
    for label in NodeLabel:
        assert f"FOR (n:{label.value}) REQUIRE n.node_id IS UNIQUE" in cypher
    assert cypher.count("IF NOT EXISTS") == len(NodeLabel)
    assert "DETACH DELETE" not in cypher


def _source(**overrides: object) -> GraphSource:
    values: dict[str, object] = {
        "document_id": DOC,
        "org_id": ORG,
        "kind": DocumentKind.ISSUE,
        "external_id": "issue:4",
        "title": "Retry policy",
        "body": "Ship it.",
        "created_at": WHEN,
        "updated_at": WHEN,
        "acl": (REPO,),
        "metadata": {},
        "author_source": "github",
        "author_external_id": "7",
        "author_handle": "ada",
    }
    values.update(overrides)
    return GraphSource.model_validate(values)


def _node(nodes: tuple[GraphNode, ...], label: NodeLabel) -> GraphNode:
    found = [node for node in nodes if node.label is label]
    assert len(found) == 1
    return found[0]


def _types(edges: tuple[GraphEdge, ...]) -> set[EdgeType]:
    return {edge.type for edge in edges}


def _serialized(writes: tuple[GraphWrite, ...]) -> str:
    return json.dumps([item.parameters for item in writes], default=str)


class _Recording:
    def __init__(self) -> None:
        self.reads = 0

    async def execute(self, statements: Sequence[GraphWrite]) -> None:
        return None

    async def read(self, statement: GraphWrite) -> list[dict[str, object]]:
        self.reads += 1
        return []
