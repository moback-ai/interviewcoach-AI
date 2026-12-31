"""LLM providers: OpenRouter (main work) and Bedrock (yes/no gates); see common/llm/settings.py."""
from common.llm.bedrock import BedrockError, is_fatal_llm_error
from common.llm.factory import (
    chat,
    chat_stream,
    get_llm_diagnostics,
    get_llm_gate_diagnostics,
    provider_name,
)

__all__ = [
    "BedrockError",
    "chat",
    "chat_stream",
    "get_llm_diagnostics",
    "get_llm_gate_diagnostics",
    "is_fatal_llm_error",
    "provider_name",
]
