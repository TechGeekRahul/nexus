"""LiteLLM gateway. Application code asks for an alias; settings pick the provider model."""

from nexus_core.llm.complete import (
    CANDIDATE_PROMPT,
    EXTRACT_PROMPT,
    Completer,
    StructuredCompleter,
    build_completer,
    load_prompt,
)
from nexus_core.llm.embeddings import Embedder, LiteLLMEmbedder, build_embedder
from nexus_core.llm.rerank import Reranker, build_reranker, ollama_reranker

__all__ = [
    "CANDIDATE_PROMPT",
    "EXTRACT_PROMPT",
    "Completer",
    "Embedder",
    "LiteLLMEmbedder",
    "Reranker",
    "StructuredCompleter",
    "build_completer",
    "build_embedder",
    "build_reranker",
    "load_prompt",
    "ollama_reranker",
]
