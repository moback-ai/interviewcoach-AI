"""Model routing: main work -> OpenRouter, yes/no gates -> Bedrock (see common/llm/settings.py)."""
import pytest

import common.runtime_config as runtime_config
from common.llm import factory, settings

TERRA = "openai/gpt-5.6-terra"
NOVA = "apac.amazon.nova-lite-v1:0"


@pytest.fixture
def llm_config():
    original = dict(runtime_config._CONFIG)
    runtime_config._CONFIG.clear()

    def _set(**values):
        runtime_config._CONFIG.update(values)

    yield _set
    runtime_config._CONFIG.clear()
    runtime_config._CONFIG.update(original)


def test_looks_like_bedrock_model():
    assert settings.looks_like_bedrock_model(NOVA) is True
    assert settings.looks_like_bedrock_model("amazon.nova-lite-v1:0") is True
    assert settings.looks_like_bedrock_model("arn:aws:bedrock:ap-south-1:1:inference-profile/x") is True
    assert settings.looks_like_bedrock_model(TERRA) is False
    assert settings.looks_like_bedrock_model("openai/gpt-4o-mini") is False
    assert settings.looks_like_bedrock_model("") is False


def test_main_uses_openrouter_and_gate_uses_bedrock(llm_config):
    llm_config(OPENROUTER_MODEL=TERRA, BEDROCK_MODEL=NOVA)

    assert settings.resolve_model() == TERRA
    assert settings.resolve_model("default") == TERRA
    assert settings.resolve_model(gate=True) == NOVA
    assert settings.resolve_model("openai/gpt-5") == "openai/gpt-5"
    assert factory.provider_name() == "openrouter"


def test_explicit_model_id_picks_its_provider(llm_config):
    llm_config(OPENROUTER_MODEL=TERRA, BEDROCK_MODEL=NOVA)

    assert settings.provider_key_for_model(TERRA) == "openrouter"
    assert settings.provider_key_for_model(NOVA) == "bedrock"


def test_bedrock_only_config_serves_everything_from_bedrock(llm_config):
    llm_config(BEDROCK_MODEL=NOVA)

    assert settings.resolve_model() == NOVA
    assert settings.resolve_model(gate=True) == NOVA
    assert factory.provider_name() == "bedrock"
    assert factory.get_llm_gate_diagnostics() is None


def test_openrouter_only_config_gates_fall_back_to_main_model(llm_config):
    llm_config(OPENROUTER_MODEL=TERRA)

    assert settings.resolve_model(gate=True) == TERRA


def test_old_key_names_are_ignored(llm_config):
    llm_config(
        BEDROCK_CHAT_MODEL=NOVA,
        OPENROUTER_CHAT_MODEL=TERRA,
        LLM_MAX_TOKENS="1024",
        LLM_PROVIDER="bedrock",
    )

    assert settings.bedrock_model() == ""
    assert settings.openrouter_model() == ""
    assert settings.llm_env("BEDROCK_MAX_TOKENS") == ""
