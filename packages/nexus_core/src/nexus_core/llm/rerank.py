"""Cross-encoder reranking. Ollama uses its rerank route; other models use LiteLLM."""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Protocol

import httpx

from nexus_core.config import Settings
from nexus_core.guardrails.pii import redact_text, sends_text_externally

RerankCall = Callable[..., Awaitable[object]]


class Reranker(Protocol):
    async def rerank(self, query: str, texts: list[str]) -> list[float]: ...


class RerankTransport(Protocol):
    async def post(self, url: str, payload: Mapping[str, object]) -> object: ...


class HttpxRerankTransport:
    """POST a rerank body. Redirects are not followed."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def post(self, url: str, payload: Mapping[str, object]) -> object:
        response = await self._client.post(url, json=dict(payload), headers={"User-Agent": "nexus"})
        if response.status_code != 200:
            raise RuntimeError("rerank request failed")
        try:
            decoded: object = response.json()
        except json.JSONDecodeError:
            raise RuntimeError("rerank request failed") from None
        return decoded


class LiteLLMReranker:
    """Rerank with a provider model. External providers receive redacted text."""

    def __init__(self, *, model: str, call: RerankCall | None = None) -> None:
        if not model:
            raise ValueError("rerank model is not configured")
        self._model = model
        self._external = sends_text_externally(model)
        self._call = litellm_rerank if call is None else call

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        sent_query = redact_text(query) if self._external else query
        sent_texts = [redact_text(text) if self._external else text for text in texts]
        try:
            payload = await self._call(model=self._model, query=sent_query, documents=sent_texts)
        except Exception:
            raise RuntimeError("rerank request failed") from None
        return relevance_scores(payload, len(texts))


class OllamaReranker:
    """Call ``POST {ollama}/api/rerank`` with the model name settings configured."""

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        transport: RerankTransport | None = None,
    ) -> None:
        if not model.startswith("ollama/"):
            raise ValueError("ollama reranker requires an ollama model")
        self._model = model.removeprefix("ollama/")
        self._url = base_url.rstrip("/") + "/api/rerank"
        self._transport = transport

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        body = {"model": self._model, "query": query, "documents": texts, "top_n": len(texts)}
        payload = await self._post(body)
        return relevance_scores(payload, len(texts))

    async def _post(self, body: dict[str, object]) -> object:
        if self._transport is not None:
            return await self._transport.post(self._url, body)
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            return await HttpxRerankTransport(client).post(self._url, body)


def build_reranker(
    settings: Settings,
    *,
    call: RerankCall | None = None,
    transport: RerankTransport | None = None,
) -> Reranker:
    """Build the reranker for ``nexus-rerank``. Ollama stays on the configured host."""
    model = settings.llm_rerank_model
    if model.startswith("ollama/"):
        return OllamaReranker(
            model=model,
            base_url=settings.ollama_base_url,
            transport=transport,
        )
    return LiteLLMReranker(model=model, call=call)


def ollama_reranker(settings: Settings, client: httpx.AsyncClient) -> OllamaReranker:
    """Reranker bound to an ``httpx`` client the caller owns."""
    model = settings.llm_rerank_model
    return OllamaReranker(
        model=model,
        base_url=settings.ollama_base_url,
        transport=HttpxRerankTransport(client),
    )


def relevance_scores(payload: object, count: int) -> list[float]:
    """Map provider results back onto the original document order."""
    raw = payload.get("results") if isinstance(payload, dict) else getattr(payload, "results", None)
    if not isinstance(raw, list):
        raise ValueError("rerank result is invalid")
    scores = [0.0] * count
    seen: set[int] = set()
    for item in raw:
        index = _int_field(item, "index")
        score = _float_field(item, "relevance_score")
        if index < 0 or index >= count or index in seen:
            raise ValueError("rerank result is invalid")
        seen.add(index)
        scores[index] = score
    return scores


async def litellm_rerank(*, model: str, query: str, documents: list[str]) -> object:
    import litellm

    litellm.suppress_debug_info = True
    rerank: Callable[..., Awaitable[object]] = litellm.arerank
    return await rerank(model=model, query=query, documents=documents, top_n=len(documents))


def _int_field(item: object, name: str) -> int:
    raw = item.get(name) if isinstance(item, dict) else getattr(item, name, None)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("rerank result is invalid")
    return raw


def _float_field(item: object, name: str) -> float:
    raw = item.get(name) if isinstance(item, dict) else getattr(item, name, None)
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ValueError("rerank result is invalid")
    return float(raw)
