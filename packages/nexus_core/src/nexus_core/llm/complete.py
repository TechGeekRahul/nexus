"""Structured completions. The model text is validated, then the provider error is discarded."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ValidationError

from nexus_core.config import Settings
from nexus_core.guardrails.pii import redact_text, sends_text_externally

CompletionCall = Callable[..., Awaitable[object]]

CANDIDATE_PROMPT = "decision_candidate_v1.txt"
EXTRACT_PROMPT = "decision_extract_v1.txt"
ASK_CLASSIFY_PROMPT = "ask_classify_v1.txt"
ASK_ANSWER_PROMPT = "ask_answer_v1.txt"
INCIDENT_PROMPT = "incident_hypothesis_v1.txt"
_PROMPTS = frozenset(
    {CANDIDATE_PROMPT, EXTRACT_PROMPT, ASK_CLASSIFY_PROMPT, ASK_ANSWER_PROMPT, INCIDENT_PROMPT}
)
_ATTEMPTS = 2


class Completer(Protocol):
    async def complete(
        self,
        *,
        system: str,
        user: str,
        response_model: type[BaseModel],
    ) -> BaseModel: ...


class StructuredCompleter:
    """Call the alias from settings. External providers receive redacted text."""

    def __init__(
        self,
        *,
        model: str,
        api_base: str | None,
        call: CompletionCall | None = None,
    ) -> None:
        if not model:
            raise ValueError("completion model is not configured")
        self._model = model
        self._api_base = api_base
        self._external = sends_text_externally(model)
        self._call = litellm_complete if call is None else call

    async def complete[ModelT: BaseModel](
        self,
        *,
        system: str,
        user: str,
        response_model: type[ModelT],
    ) -> ModelT:
        outgoing = redact_text(user) if self._external else user
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": outgoing},
        ]
        failure: ValueError | None = None
        for _attempt in range(_ATTEMPTS):
            try:
                payload = await self._call(
                    model=self._model,
                    messages=messages,
                    response_model=response_model,
                    api_base=self._api_base,
                )
            except Exception:
                raise RuntimeError("completion request failed") from None
            try:
                return model_from_response(payload, response_model)
            except ValueError as exc:
                failure = exc
        if failure is None:
            raise RuntimeError("completion request failed")
        raise failure


def build_completer(
    settings: Settings,
    *,
    tier: str,
    call: CompletionCall | None = None,
) -> StructuredCompleter:
    """Use ``nexus-fast`` or ``nexus-smart``. Ollama calls stay on ``ollama_base_url``."""
    if tier == "fast":
        model = settings.llm_fast_model
    elif tier == "smart":
        model = settings.llm_smart_model
    else:
        raise ValueError("completion tier is invalid")
    api_base = settings.ollama_base_url if model.startswith("ollama/") else None
    return StructuredCompleter(model=model, api_base=api_base, call=call)


def load_prompt(name: str) -> str:
    """Read a versioned prompt. The name has to be one of the shipped files."""
    if name not in _PROMPTS:
        raise ValueError("prompt is not available")
    path = Path(__file__).parent / "prompts" / name
    return path.read_text(encoding="utf-8")


def model_from_response[ModelT: BaseModel](payload: object, response_model: type[ModelT]) -> ModelT:
    """Validate the message content. The failure text does not include that content."""
    content = _message_content(payload)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("model output is invalid")
    try:
        return response_model.model_validate_json(content)
    except (ValidationError, ValueError):
        raise ValueError("model output is invalid") from None


async def litellm_complete(
    *,
    model: str,
    messages: list[dict[str, str]],
    response_model: type[BaseModel],
    api_base: str | None,
) -> object:
    """Call LiteLLM with a schema. The model string comes from settings."""
    import litellm

    litellm.suppress_debug_info = True
    kwargs: dict[str, object] = {"response_format": response_model, "temperature": 0}
    if api_base is not None:
        kwargs["api_base"] = api_base
    complete: Callable[..., Awaitable[object]] = litellm.acompletion
    return await complete(model=model, messages=messages, **kwargs)


def _message_content(payload: object) -> object:
    choices = (
        payload.get("choices") if isinstance(payload, dict) else getattr(payload, "choices", None)
    )
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
    if isinstance(message, dict):
        return message.get("content")
    if message is None:
        return None
    return getattr(message, "content", None)
