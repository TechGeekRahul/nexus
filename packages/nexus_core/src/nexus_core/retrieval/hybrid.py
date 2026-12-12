"""Reciprocal rank fusion and cross-encoder ordering."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from nexus_core.llm.rerank import Reranker

RRF_K = 60
RERANK_LIMIT = 20


class RetrievedChunk(BaseModel):
    """One ACL-filtered chunk an answer may cite."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    ordinal: int
    text: str
    url: str | None
    title: str | None
    score: float


@dataclass(frozen=True)
class Candidate:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    ordinal: int
    text: str
    url: str | None
    title: str | None


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[uuid.UUID]],
    *,
    k: int = RRF_K,
) -> list[tuple[uuid.UUID, float]]:
    """Fuse ranked lists. A hit in both lists outranks a hit in only one."""
    if k < 1:
        raise ValueError("rrf k must be positive")
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))


def fuse_candidates(
    vector_hits: Sequence[Candidate],
    text_hits: Sequence[Candidate],
    *,
    k: int = RRF_K,
) -> list[tuple[Candidate, float]]:
    """Merge the two candidate lists. The first copy of a chunk keeps its text."""
    found: dict[uuid.UUID, Candidate] = {}
    for candidate in (*vector_hits, *text_hits):
        found.setdefault(candidate.chunk_id, candidate)
    fused = reciprocal_rank_fusion(
        ([item.chunk_id for item in vector_hits], [item.chunk_id for item in text_hits]),
        k=k,
    )
    return [(found[chunk_id], score) for chunk_id, score in fused]


async def order_hits(
    query: str,
    fused: Sequence[tuple[Candidate, float]],
    reranker: Reranker,
    *,
    limit: int,
) -> list[RetrievedChunk]:
    """Rerank the fused head and return the highest scoring chunks."""
    if limit < 1:
        raise ValueError("result limit must be positive")
    pool = list(fused[:RERANK_LIMIT])
    if not pool:
        return []
    scores = await reranker.rerank(query, [candidate.text for candidate, _score in pool])
    if len(scores) != len(pool):
        raise ValueError("rerank count does not match candidates")
    ranked = sorted(
        zip(pool, scores, strict=True),
        key=lambda item: (-item[1], -item[0][1], str(item[0][0].chunk_id)),
    )
    return [
        RetrievedChunk(
            chunk_id=candidate.chunk_id,
            document_id=candidate.document_id,
            ordinal=candidate.ordinal,
            text=candidate.text,
            url=candidate.url,
            title=candidate.title,
            score=score,
        )
        for (candidate, _rrf), score in ranked[:limit]
    ]


def normalize_request(query: str, principals: Sequence[str]) -> tuple[str, tuple[str, ...]] | None:
    """Return the cleaned query and principals, or None when there is nothing to search."""
    cleaned = query.strip()
    allowed = tuple(dict.fromkeys(item.strip() for item in principals if item.strip()))
    if not cleaned or not allowed:
        return None
    return cleaned, allowed
