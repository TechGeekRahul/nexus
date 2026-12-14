"""The frozen sample and a Slack export replay without a token."""

import json
import uuid
from io import BytesIO
from zipfile import ZipFile

import pytest

from nexus_core.db.enums import DocumentKind
from nexus_core.demo import documents_from_slack_export, load_demo_corpus
from nexus_core.graph.model import EdgeType, GraphSource, NodeLabel
from nexus_core.graph.project import project_document, project_edges


def test_the_sample_replays_the_same_documents() -> None:
    first = load_demo_corpus(repo="nexus-demo/billing")
    second = load_demo_corpus(repo="nexus-demo/billing")
    assert [item.content_hash for item in first.github] == [
        item.content_hash for item in second.github
    ]
    assert [item.content_hash for item in first.slack] == [
        item.content_hash for item in second.slack
    ]
    issue = next(item for item in first.github if item.kind is DocumentKind.ISSUE)
    thread = next(item for item in first.slack if item.kind is DocumentKind.SLACK_THREAD)
    assert issue.metadata["number"] == 12
    assert "https://github.com/nexus-demo/billing/issues/12" in (thread.body or "")
    assert issue.acl_principals == ("github:repo:nexus-demo/billing",)


def test_the_slack_thread_references_the_sample_issue() -> None:
    corpus = load_demo_corpus(repo="nexus-demo/billing")
    thread = next(item for item in corpus.slack if item.kind is DocumentKind.SLACK_THREAD)
    source = GraphSource(
        document_id=uuid.UUID(int=1),
        org_id=uuid.UUID(int=2),
        kind=thread.kind,
        external_id=thread.external_id,
        body=thread.body,
        created_at=thread.created_at,
        updated_at=thread.updated_at,
        acl=thread.acl_principals,
        metadata=dict(thread.metadata),
        author_source="slack",
        author_external_id="U0ADA",
    )
    nodes = project_document(source)
    edges = project_edges(source, nodes)
    referenced = [node.key for node in nodes if node.label is NodeLabel.ISSUE]
    assert referenced == ["nexus-demo/billing/issue/12"]
    assert EdgeType.REFERENCES in {edge.type for edge in edges}


def test_a_configured_repo_renames_the_sample() -> None:
    corpus = load_demo_corpus(repo="pallets/flask")
    assert corpus.repo == "pallets/flask"
    assert corpus.github[0].acl_principals == ("github:repo:pallets/flask",)
    assert all("nexus-demo/billing" not in (item.body or "") for item in corpus.slack)
    with pytest.raises(ValueError, match="demo repo"):
        load_demo_corpus(repo="../evil")


def test_a_slack_export_zip_rejects_a_path_escape() -> None:
    payload = _zip({"../evil.json": "UNIQUEBODY"})
    with pytest.raises(ValueError, match="slack export is invalid") as exc_info:
        documents_from_slack_export(payload)
    assert "UNIQUEBODY" not in str(exc_info.value)


def test_a_slack_export_zip_maps_the_channel_thread() -> None:
    corpus = load_demo_corpus(repo="nexus-demo/billing")
    payload = _zip(
        {
            "channels.json": json.dumps([{"id": "C0DEMO01", "name": "decisions"}]),
            "decisions/2026-03-02.json": json.dumps(
                [
                    {
                        "type": "message",
                        "user": "U0ADA",
                        "text": "Cap retries at three.",
                        "ts": "1740000000.000100",
                        "reply_count": 1,
                    }
                ]
            ),
        }
    )
    documents = documents_from_slack_export(payload)
    assert documents[0].external_id == "slack:C0DEMO01:1740000000.000100"
    assert documents[0].kind is DocumentKind.SLACK_THREAD
    assert documents[0].content_hash
    assert corpus.slack[0].acl_principals == ("slack:channel:C0DEMO01",)


def _zip(files: dict[str, str]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()
