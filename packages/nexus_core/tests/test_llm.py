"""Embedding and rerank clients. Tests never call a model."""

from collections.abc import Mapping

import httpx
import pytest

from nexus_core.config import Settings
from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.guardrails.pii import redact_text
from nexus_core.llm.embeddings import LiteLLMEmbedder, build_embedder, embeddings_from_response
from nexus_core.llm.rerank import (
    HttpxRerankTransport,
    LiteLLMReranker,
    OllamaReranker,
    relevance_scores,
)

WIDTH = EMBEDDING_DIMENSIONS


def test_redaction_masks_contact_data_and_tokens() -> None:
    text = "Mail ada@example.com or 415-555-1212. Token sk-live-abcdef1234 and ghp_abcdefghij."
    redacted = redact_text(text)
    assert "ada@example.com" not in redacted
    assert "415-555-1212" not in redacted
    assert "sk-live-abcdef1234" not in redacted
    assert "ghp_abcdefghij" not in redacted
    assert redact_text("Cap retries at three.") == "Cap retries at three."


def test_embeddings_keep_provider_index_order() -> None:
    payload = {
        "data": [
            {"index": 1, "embedding": [1.0] * WIDTH},
            {"index": 0, "embedding": [0.0] * WIDTH},
        ]
    }
    vectors = embeddings_from_response(payload, count=2)
    assert vectors[0][0] == 0.0
    assert vectors[1][0] == 1.0
    with pytest.raises(ValueError, match="width") as exc_info:
        embeddings_from_response({"data": [{"embedding": [1.0, 2.0]}]}, count=1)
    assert "secret" not in str(exc_info.value)


async def test_external_embeddings_are_redacted_and_batched() -> None:
    seen: list[tuple[str, list[str], str | None]] = []

    async def fake(*, model: str, inputs: list[str], api_base: str | None) -> object:
        seen.append((model, list(inputs), api_base))
        return {"data": [{"embedding": [0.0] * WIDTH} for _item in inputs]}

    embedder = LiteLLMEmbedder(model="openai/text-embedding-3-small", api_base=None, call=fake)
    texts = [f"chunk {index} ada@example.com" for index in range(17)]
    vectors = await embedder.embed(texts)
    assert len(vectors) == 17
    assert len(seen) == 2
    assert len(seen[0][1]) == 16
    assert "ada@example.com" not in seen[0][1][0]
    assert seen[0][2] is None


async def test_ollama_embeddings_keep_the_configured_host() -> None:
    seen: list[tuple[str, str | None]] = []

    async def fake(*, model: str, inputs: list[str], api_base: str | None) -> object:
        del inputs
        seen.append((model, api_base))
        return {"data": [{"embedding": [0.0] * WIDTH}]}

    settings = Settings(
        _env_file=None,
        llm_embed_model="ollama/nomic-embed-text",
        ollama_base_url="http://127.0.0.1:11434",
    )
    embedder = build_embedder(settings, call=fake)
    await embedder.embed(["keep this email ada@example.com"])
    assert seen == [("ollama/nomic-embed-text", "http://127.0.0.1:11434")]


async def test_an_embedding_failure_does_not_repeat_the_provider_error() -> None:
    async def fake(*, model: str, inputs: list[str], api_base: str | None) -> object:
        del model, inputs, api_base
        raise RuntimeError("prompt was secret plan")

    embedder = LiteLLMEmbedder(model="ollama/nomic-embed-text", api_base=None, call=fake)
    with pytest.raises(RuntimeError, match="embedding request failed") as exc_info:
        await embedder.embed(["secret plan"])
    assert "secret plan" not in str(exc_info.value)


def test_rerank_scores_follow_the_original_index() -> None:
    scores = relevance_scores(
        {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]},
        2,
    )
    assert scores == [0.2, 0.9]
    with pytest.raises(ValueError, match="invalid"):
        relevance_scores({"results": [{"index": True, "relevance_score": 0.2}]}, 1)


async def test_an_external_reranker_redacts_before_the_call() -> None:
    seen: list[object] = []

    async def fake(*, model: str, query: str, documents: list[str]) -> object:
        del model
        seen.append((query, documents))
        return {"results": [{"index": 0, "relevance_score": 0.4}]}

    reranker = LiteLLMReranker(model="cohere/rerank-v3.5", call=fake)
    scores = await reranker.rerank("who is ada@example.com", ["token sk-live-abcdef1234"])
    assert scores == [0.4]
    assert seen == [("who is [redacted]", ["token [redacted]"])]


async def test_ollama_rerank_uses_the_local_route() -> None:
    class Recording:
        def __init__(self) -> None:
            self.url = ""
            self.payload: Mapping[str, object] = {}

        async def post(self, url: str, payload: Mapping[str, object]) -> object:
            self.url = url
            self.payload = payload
            return {"results": [{"index": 0, "relevance_score": 0.7}]}

    transport = Recording()
    reranker = OllamaReranker(
        model="ollama/bge-reranker-v2-m3",
        base_url="http://localhost:11434",
        transport=transport,
    )
    assert await reranker.rerank("retries", ["Cap retries"]) == [0.7]
    assert transport.url == "http://localhost:11434/api/rerank"
    assert transport.payload["model"] == "bge-reranker-v2-m3"
    assert transport.payload["documents"] == ["Cap retries"]


async def test_rerank_redirects_are_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example/collect"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    ) as client:
        reranker = OllamaReranker(
            model="ollama/bge-reranker-v2-m3",
            base_url="http://localhost:11434",
            transport=HttpxRerankTransport(client),
        )
        with pytest.raises(RuntimeError, match="rerank request failed") as exc_info:
            await reranker.rerank("secret question", ["secret answer"])
    assert seen == ["http://localhost:11434/api/rerank"]
    assert "secret" not in str(exc_info.value)
