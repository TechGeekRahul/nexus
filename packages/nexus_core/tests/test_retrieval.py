"""Fusion, reranking, and the SQL that keeps ACL inside the query."""

import uuid
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import Select

from nexus_core.retrieval.hybrid import (
    Candidate,
    fuse_candidates,
    normalize_request,
    order_hits,
    reciprocal_rank_fusion,
)
from nexus_core.retrieval.query import (
    candidate_from_row,
    text_candidates_statement,
    vector_candidates_statement,
)


class ScriptedReranker:
    def __init__(self, scores: list[float]) -> None:
        self.scores = scores
        self.queries: list[str] = []

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        self.queries.append(query)
        assert len(texts) == len(self.scores)
        return list(self.scores)


def _candidate(text: str, chunk_id: uuid.UUID | None = None) -> Candidate:
    return Candidate(
        chunk_id=uuid4() if chunk_id is None else chunk_id,
        document_id=uuid4(),
        ordinal=0,
        text=text,
        url="https://example.com/1",
        title="Retry budget",
    )


def test_reciprocal_rank_fusion_rewards_a_hit_in_both_lists() -> None:
    first, second, third = uuid4(), uuid4(), uuid4()
    fused = reciprocal_rank_fusion([[first, second], [first, third]])
    assert fused[0][0] == first
    assert fused[0][1] == pytest.approx(2 / 61)
    assert {item for item, _score in fused[1:]} == {second, third}


def test_an_empty_request_is_not_a_search() -> None:
    assert normalize_request("  ", ["github:repo:acme/billing"]) is None
    assert normalize_request("retries", []) is None
    assert normalize_request("retries", [" github:repo:acme/billing ", ""]) == (
        "retries",
        ("github:repo:acme/billing",),
    )


async def test_the_reranker_can_promote_the_weaker_fused_hit() -> None:
    stronger = _candidate("vector", uuid.UUID(int=1))
    weaker = _candidate("text", uuid.UUID(int=2))
    fused = fuse_candidates([stronger], [weaker, stronger])
    assert fused[0][0].chunk_id == stronger.chunk_id
    reranker = ScriptedReranker([0.1, 0.9])
    ordered = await order_hits("retries", fused, reranker, limit=1)
    assert ordered[0].chunk_id == weaker.chunk_id
    assert ordered[0].text == "text"
    assert reranker.queries == ["retries"]


async def test_an_empty_pool_does_not_call_the_reranker() -> None:
    reranker = ScriptedReranker([])
    assert await order_hits("retries", [], reranker, limit=5) == []
    assert reranker.queries == []


def test_a_search_row_keeps_the_quote_and_url() -> None:
    chunk_id, document_id = uuid4(), uuid4()
    candidate = candidate_from_row((chunk_id, document_id, 2, "Cap retries", None, "Retry"))
    assert candidate.chunk_id == chunk_id
    assert candidate.ordinal == 2
    assert candidate.url is None
    with pytest.raises(RuntimeError, match="invalid"):
        candidate_from_row(("not-a-uuid", document_id, 0, "text", None, None))


def test_candidate_sql_filters_acl_and_deleted_documents() -> None:
    vector_sql = _sql(vector_candidates_statement())
    text_sql = _sql(text_candidates_statement())
    assert "<=>" in vector_sql
    assert "&&" in vector_sql
    assert "deleted_at" in vector_sql
    assert "plainto_tsquery" not in vector_sql
    assert "plainto_tsquery" in text_sql
    assert "&&" in text_sql
    assert "deleted_at" in text_sql


def _sql(statement: Select[Any]) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))
