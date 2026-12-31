"""Required and optional keys for interviewcoach/prod/app Secrets Manager JSON."""
from __future__ import annotations

from common.llm.settings import bedrock_model, openrouter_model
from common.runtime_config import all_config_keys, is_secrets_mode, load_runtime_config, optional_env

REQUIRED_SECRET_KEYS = (
    "STT_PRIMARY",
    "S3_BUCKET",
    "STORAGE_BACKEND",
    "STORAGE_PATH",
    "UPLOAD_FOLDER",
    "REDIS_URL",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "JWT_SECRET",
    "DOMAIN",
    "DODO_PAYMENTS_API_KEY",
    "DODO_WEBHOOK_SECRET",
    "DODO_PRODUCT_ID",
    "DODO_ENV",
)

OPTIONAL_SECRET_KEYS = (
    "STT_FALLBACK",
    # Bedrock (yes/no gates; or main work when no OpenRouter model is set)
    "BEDROCK_MODEL",
    "BEDROCK_MAX_TOKENS",
    "BEDROCK_TEMPERATURE",
    "BEDROCK_SEND_TEMPERATURE",
    "BEDROCK_REASONING_EFFORT",
    "BEDROCK_MAX_INPUT_CHARS",
    "BEDROCK_MAX_ATTEMPTS",
    "BEDROCK_CONNECT_TIMEOUT_SECONDS",
    "BEDROCK_READ_TIMEOUT_SECONDS",
    "BEDROCK_DIAGNOSTICS_CACHE_SECONDS",
    # OpenRouter (main work: question generation, interview turns)
    "OPENROUTER_MODEL",
    "OPENROUTER_MAX_TOKENS",
    "OPENROUTER_TEMPERATURE",
    "OPENROUTER_REASONING_EFFORT",
    "OPENROUTER_TIMEOUT_SECONDS",
    "OPENROUTER_DIAGNOSTICS_CACHE_SECONDS",
    "OPENROUTER_BASE_URL",
    "OPENROUTER_API_KEY",
    "OPENROUTER_STT_MODEL",
    "QUESTION_GEN_TIMEOUT_SECONDS",
    "GENERATE_ANSWERS_TIMEOUT_SECONDS",
    "INTERVIEW_REASONING_EFFORT",
    "READINESS_STRICT_AI",
    "WHISPER_MODEL",
    "WHISPER_LANGUAGE",
    "STT_S3_BUCKET",
    "TRANSCRIBE_REGION",
    "TRANSCRIBE_LANGUAGE_CODE",
    "INTERVIEW_SERVER_TTS",
    "INTERVIEW_MAX_CONCURRENT",
    "INTERVIEW_QUEUE_WAIT_SECONDS",
    "INTERVIEW_RESPONSE_TIMEOUT_SECONDS",
    "PUBLIC_STORAGE_URL",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USER",
    "SMTP_PASSWORD",
    "SMTP_USE_SSL",
    "MAIL_FROM",
    "DB_POOL_MIN",
    "DB_POOL_MAX",
    "FREE_INTERVIEW_LIMIT",
    "DODO_CHECKOUT_EXPIRY_MINUTES",
    "CHECKOUT_MAINTENANCE_TOKEN",
    "ADMIN_LOG_ROOT",
    "BACKEND_API_BASE",
)


def _stt_chain() -> list[str]:
    primary = (optional_env("STT_PRIMARY", "amazon") or "amazon").strip().lower()
    fallback = (optional_env("STT_FALLBACK", "") or "").strip().lower()
    order: list[str] = []
    for name in (primary, fallback):
        for part in name.split(","):
            part = part.strip()
            if part and part not in order:
                order.append(part)
    return order


def validate_secrets_config() -> dict:
    """Return validation report; raise if required keys missing in secrets mode."""
    load_runtime_config()
    if not is_secrets_mode():
        return {"ok": True, "mode": "environment", "missing": []}

    present = all_config_keys()
    required = list(REQUIRED_SECRET_KEYS)
    # LLM: at least one of OPENROUTER_MODEL / BEDROCK_MODEL.
    has_openrouter = bool(openrouter_model().strip())
    has_bedrock = bool(bedrock_model().strip())
    if not has_openrouter and not has_bedrock:
        required += ["OPENROUTER_MODEL (or BEDROCK_MODEL)"]
    if has_openrouter:
        required.append("OPENROUTER_API_KEY")
    if has_bedrock:
        required.append("BEDROCK_REGION")
    if "openrouter" in _stt_chain() and "OPENROUTER_API_KEY" not in required:
        required.append("OPENROUTER_API_KEY")
    missing = [
        key for key in required
        if " " in key or key not in present or not optional_env(key)
    ]
    report = {
        "ok": not missing,
        "mode": "secrets_manager",
        "missing": missing,
        "present_count": len(present),
    }
    if missing:
        raise RuntimeError(
            "Secrets Manager JSON is missing required keys: " + ", ".join(missing)
        )
    return report
