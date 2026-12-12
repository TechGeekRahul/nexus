"""Embeddings through LiteLLM. Callers pass the ``nexus-embed`` model from settings."""

from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol

from nexus_core.config import Settings
from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.guardrails.pii import redact_text, sends_text_externally

EMBED_BATCH = 16

EmbeddingCall = Callable[..., Awaitable[object]]


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class LiteLLMEmbedder:
    """Embed text with the configured model. External providers receive redacted text."""

    def __init__(
        self,
        *,
        model: str,
        api_base: str | None,
        call: EmbeddingCall | None = None,
    ) -> None:
        if not model:
            raise ValueError("embedding model is not configured")
        self._model = model
        self._api_base = api_base
        self._external = sends_text_externally(model)
        self._call = litellm_embed if call is None else call

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        outgoing = [redact_text(text) if self._external else text for text in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(outgoing), EMBED_BATCH):
            batch = outgoing[start : start + EMBED_BATCH]
            try:
                payload = await self._call(model=self._model, inputs=batch, api_base=self._api_base)
            except Exception:
                raise RuntimeError("embedding request failed") from None
            vectors.extend(embeddings_from_response(payload, count=len(batch)))
        return vectors


def build_embedder(settings: Settings, *, call: EmbeddingCall | None = None) -> LiteLLMEmbedder:
    """Use the process embed model. Ollama calls stay on ``ollama_base_url``."""
    model = settings.llm_embed_model
    api_base = settings.ollama_base_url if model.startswith("ollama/") else None
    return LiteLLMEmbedder(model=model, api_base=api_base, call=call)


def embeddings_from_response(payload: object, *, count: int) -> list[list[float]]:
    """Read vectors in input order and reject a width other than the schema width."""
    data = payload.get("data") if isinstance(payload, dict) else getattr(payload, "data", None)
    if not isinstance(data, list) or len(data) != count:
        raise ValueError("embedding count does not match the input")
    ordered = sorted(enumerate(data), key=lambda item: _index(item[1], item[0]))
    vectors: list[list[float]] = []
    for _, item in ordered:
        raw = item.get("embedding") if isinstance(item, dict) else getattr(item, "embedding", None)
        if not isinstance(raw, list):
            raise ValueError("embedding width is 0")
        vector = [_number(value) for value in raw]
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(f"embedding width is {len(vector)}")
        vectors.append(vector)
    return vectors


async def litellm_embed(*, model: str, inputs: Sequence[str], api_base: str | None) -> object:
    """Call LiteLLM. The model string comes from settings, not from this function."""
    import litellm

    litellm.suppress_debug_info = True
    kwargs: dict[str, object] = {}
    if api_base is not None:
        kwargs["api_base"] = api_base
    embed: Callable[..., Awaitable[object]] = litellm.aembedding
    return await embed(model=model, input=list(inputs), **kwargs)


def _index(item: object, fallback: int) -> int:
    raw = item.get("index") if isinstance(item, dict) else getattr(item, "index", None)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return fallback
    return raw


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("embedding values are invalid")
    return float(value)
