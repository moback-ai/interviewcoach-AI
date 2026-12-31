"""LLM configuration: two providers (OpenRouter, Bedrock) and no provider switch.

Keys (Secrets Manager JSON in prod, backend/.env on laptops):

  OpenRouter   OPENROUTER_API_KEY, OPENROUTER_BASE_URL, OPENROUTER_MODEL,
               OPENROUTER_MAX_TOKENS, OPENROUTER_TEMPERATURE,
               OPENROUTER_REASONING_EFFORT, OPENROUTER_TIMEOUT_SECONDS
  Bedrock      BEDROCK_REGION, BEDROCK_MODEL, BEDROCK_MAX_TOKENS,
               BEDROCK_TEMPERATURE, BEDROCK_SEND_TEMPERATURE,
               BEDROCK_REASONING_EFFORT, BEDROCK_MAX_INPUT_CHARS

Which provider serves a call:
  * main work (question generation, interview turns, parsing, evaluation, support bot):
    OpenRouter when OPENROUTER_MODEL is set, otherwise Bedrock.
  * yes/no gates (resume/JD type check, technical-role check):
    Bedrock when BEDROCK_MODEL is set, otherwise the main model.
  * a model id passed explicitly picks its own provider: OpenRouter ids always contain
    "/" (e.g. openai/gpt-5.6-terra); Bedrock ids never do (e.g. apac.amazon.nova-lite-v1:0).
"""
from __future__ import annotations

from common.runtime_config import optional_env

# Callers that mean "use the configured default model" pass None, "" or one of these.
_DEFAULT_PLACEHOLDERS = frozenset({"", "default"})


def llm_env(name: str, default: str = "") -> str:
    """Read an LLM setting (Secrets Manager JSON in prod, backend/.env locally)."""
    return optional_env(name, "") or default


def openrouter_model() -> str:
    return llm_env("OPENROUTER_MODEL")


def bedrock_model() -> str:
    return llm_env("BEDROCK_MODEL")


def main_model() -> str:
    """Model for question generation, interview turns, parsing and evaluation."""
    return openrouter_model() or bedrock_model()


def gate_model() -> str:
    """Cheap model for yes/no gates (document type, technical role)."""
    return bedrock_model() or openrouter_model()


def looks_like_bedrock_model(model: str | None) -> bool:
    """OpenRouter ids are "vendor/model"; Bedrock ids (or inference-profile ARNs) are not."""
    value = (model or "").strip().lower()
    if not value:
        return False
    if value.startswith("arn:aws"):
        return True
    return "/" not in value


def provider_key_for_model(model: str | None) -> str:
    """Return "openrouter" or "bedrock" for a resolved model id."""
    value = (model or "").strip()
    if value and value == openrouter_model():
        return "openrouter"
    if value and value == bedrock_model():
        return "bedrock"
    return "bedrock" if looks_like_bedrock_model(value) else "openrouter"


def resolve_model(model: str | None = None, *, gate: bool = False) -> str:
    """Explicit model wins; None/"" resolve to the main model (or the gate model)."""
    requested = (model or "").strip()
    if requested.lower() not in _DEFAULT_PLACEHOLDERS:
        return requested
    return gate_model() if gate else main_model()
