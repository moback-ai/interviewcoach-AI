"""Routes each LLM call to OpenRouter or Bedrock (see common/llm/settings.py for the rules)."""
from __future__ import annotations

import threading
from typing import Any, Iterator

from common.llm.base import LLMProvider
from common.llm.settings import (
    gate_model,
    main_model,
    provider_key_for_model,
    resolve_model,
)

_PROVIDERS: dict[str, LLMProvider] = {}
_LOCK = threading.Lock()


def get_provider(key: str) -> LLMProvider:
    """Return the shared provider instance for "openrouter" or "bedrock"."""
    with _LOCK:
        provider = _PROVIDERS.get(key)
        if provider is not None:
            return provider
        if key == "openrouter":
            from common.llm.openrouter_provider import OpenRouterLLMProvider

            provider = OpenRouterLLMProvider()
        elif key == "bedrock":
            from common.llm.bedrock import BedrockLLMProvider

            provider = BedrockLLMProvider()
        else:
            raise RuntimeError(f"Unknown LLM provider: {key}")
        _PROVIDERS[key] = provider
        return provider


def _require_model(model: str) -> str:
    if not model:
        raise RuntimeError(
            "No LLM model configured. Set OPENROUTER_MODEL and/or BEDROCK_MODEL."
        )
    return model


def provider_for_model(model: str | None = None, *, gate: bool = False) -> LLMProvider:
    return get_provider(provider_key_for_model(_require_model(resolve_model(model, gate=gate))))


def provider_name() -> str:
    """Provider that serves main work ("openrouter" or "bedrock"); no client is built."""
    return provider_key_for_model(main_model())


def chat(
    *,
    model: str | None,
    messages: list[dict[str, Any]],
    max_tokens: int | None = None,
    temperature: float | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    resolved = _require_model(resolve_model(model))
    provider = get_provider(provider_key_for_model(resolved))
    extra: dict[str, Any] = {}
    if reasoning_effort and getattr(provider, "name", "") == "openrouter":
        extra["reasoning_effort"] = reasoning_effort
    return provider.chat(
        model=resolved,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
        **extra,
    )


def chat_stream(
    *,
    model: str | None,
    messages: list[dict[str, Any]],
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> Iterator[str]:
    resolved = _require_model(resolve_model(model))
    yield from get_provider(provider_key_for_model(resolved)).chat_stream(
        model=resolved,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )


def _diagnostics_for(model: str) -> dict[str, Any]:
    key = provider_key_for_model(model)
    try:
        return get_provider(key).diagnostics()
    except Exception as exc:  # missing key / bad config must not break health endpoints
        return {"provider": key, "model": model, "ready": False, "reachable": False, "error": str(exc)}


def get_llm_diagnostics() -> dict[str, Any]:
    """Health of the provider that serves main work."""
    model = main_model()
    if not model:
        return {
            "provider": "",
            "model": "",
            "ready": False,
            "reachable": False,
            "error": "No LLM model configured. Set OPENROUTER_MODEL and/or BEDROCK_MODEL.",
        }
    return _diagnostics_for(model)


def get_llm_gate_diagnostics() -> dict[str, Any] | None:
    """Health of the yes/no gate provider, or None when it is the same provider as main."""
    gate = gate_model()
    if not gate or provider_key_for_model(gate) == provider_key_for_model(main_model()):
        return None
    return _diagnostics_for(gate)
