"""Typed startup configuration loaded once by the composition root."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast
from urllib.parse import urlsplit

Environment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_ENVIRONMENTS: Final = frozenset({"development", "test", "production"})
_LOG_LEVELS: Final = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ConfigurationError(ValueError):
    """Raised when startup configuration is absent or invalid."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated process settings with secret-safe representation."""

    environment: Environment
    data_dir: Path
    log_level: LogLevel
    telegram_bot_token: str | None
    telegram_support_chat_id: int | None = None
    backup_dir: Path = Path("backups")
    telegram_api_base_url: str | None = None
    telegram_local_files_root: Path | None = None
    telegram_persona_sticker_id: str | None = None
    media_proxy_url: str | None = None
    media_youtube_cookies_file: Path | None = None
    media_use_aria2c: bool = True
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    groq_api_key: str | None = None
    gemini_api_key: str | None = None
    cloudflare_api_token: str | None = None
    cloudflare_account_id: str | None = None
    replicate_api_token: str | None = None
    openai_proxy_url: str | None = None
    openrouter_proxy_url: str | None = None
    groq_proxy_url: str | None = None
    gemini_proxy_url: str | None = None
    openai_transcription_endpoint: str = "https://api.openai.com/v1/audio/transcriptions"
    groq_transcription_endpoint: str = "https://api.groq.com/openai/v1/audio/transcriptions"
    groq_transcription_model: str = "whisper-large-v3-turbo"
    openai_responses_endpoint: str = "https://api.openai.com/v1/responses"
    openrouter_chat_endpoint: str = "https://openrouter.ai/api/v1/chat/completions"
    groq_chat_endpoint: str = "https://api.groq.com/openai/v1/chat/completions"
    gemini_chat_endpoint: str = (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    gemini_language_model: str = "gemini-3.8-flash"
    openrouter_language_model: str = "deepseek/deepseek-v4.1-flash"
    groq_language_model: str = "openai/gpt-oss-20b"
    cloudflare_language_model: str = "@cf/openai/gpt-oss-20b"
    cloudflare_image_model: str = "@cf/black-forest-labs/flux-1-schnell"
    transcription_enabled: bool = False
    transcription_model: str = "whisper-1"
    knowledge_enabled: bool = False
    knowledge_model: str = "gemini-3.8-flash"
    ocr_enabled: bool = False
    advanced_document_ai_enabled: bool = False
    advanced_image_ai_enabled: bool = False
    advanced_routing_version: str = "advanced-v1"
    advanced_document_model: str = "gemini-3.8-flash"
    image_ai_model: str = "replicate:auto"
    replicate_generation_model: str = "black-forest-labs/flux-schnell"
    replicate_edit_model: str = "google/nano-banana"
    openai_images_endpoint: str = "https://api.openai.com/v1/images"
    otel_enabled: bool = False
    otel_endpoint: str | None = None
    otel_service_name: str = "diva-ai"
    telegram_request_timeout_seconds: int = 60
    telegram_user_rate_per_minute: int = 60
    telegram_user_rate_burst: int = 10
    telegram_global_rate_per_minute: int = 1_200
    telegram_global_rate_burst: int = 100
    telegram_update_concurrency: int = 32
    durable_max_unfinished_per_user: int = 2
    telegram_common_enabled: bool = True
    telegram_file_intake_enabled: bool = True
    billing_enabled: bool = False
    video_enabled: bool = True
    audio_enabled: bool = True
    image_enabled: bool = True
    image_max_pixels: int = 40_000_000
    image_max_output_bytes: int = 100 * 1024 * 1024
    document_enabled: bool = True
    document_max_pages: int = 500
    document_max_inputs: int = 20
    document_max_output_bytes: int = 200 * 1024 * 1024
    telegram_upload_max_bytes: int = 100 * 1024 * 1024
    http_download_max_bytes: int = 500 * 1024 * 1024
    minimum_free_disk_bytes: int = 5 * 1024 * 1024 * 1024

    def __repr__(self) -> str:
        token_state = "configured" if self.telegram_bot_token else "not configured"
        api_state = "configured" if self.telegram_api_base_url else "not configured"
        openai_state = "configured" if self.openai_api_key else "not configured"
        openrouter_state = "configured" if self.openrouter_api_key else "not configured"
        groq_state = "configured" if self.groq_api_key else "not configured"
        gemini_state = "configured" if self.gemini_api_key else "not configured"
        cloudflare_state = "configured" if self.cloudflare_api_token else "not configured"
        replicate_state = "configured" if self.replicate_api_token else "not configured"
        return (
            "Settings("
            f"environment={self.environment!r}, "
            f"data_dir={self.data_dir!r}, "
            f"log_level={self.log_level!r}, "
            f"telegram_bot_token=<{token_state}>, "
            "telegram_support_chat_id="
            f"<{('configured' if self.telegram_support_chat_id else 'not configured')}>, "
            f"backup_dir={self.backup_dir!r}, "
            f"telegram_api_base_url=<{api_state}>, "
            "telegram_local_files_root="
            f"<{('configured' if self.telegram_local_files_root else 'not configured')}>, "
            "telegram_persona_sticker_id="
            f"<{('configured' if self.telegram_persona_sticker_id else 'not configured')}>, "
            f"media_proxy_url=<{('configured' if self.media_proxy_url else 'not configured')}>, "
            "media_youtube_cookies_file="
            f"<{('configured' if self.media_youtube_cookies_file else 'not configured')}>, "
            f"media_use_aria2c={self.media_use_aria2c!r}, "
            f"openai_api_key=<{openai_state}>, "
            f"openrouter_api_key=<{openrouter_state}>, "
            f"groq_api_key=<{groq_state}>, "
            f"gemini_api_key=<{gemini_state}>, "
            f"cloudflare_api_token=<{cloudflare_state}>, "
            "cloudflare_account_id="
            f"<{('configured' if self.cloudflare_account_id else 'not configured')}>, "
            f"replicate_api_token=<{replicate_state}>, "
            f"openai_proxy_url=<{('configured' if self.openai_proxy_url else 'not configured')}>, "
            "openrouter_proxy_url="
            f"<{('configured' if self.openrouter_proxy_url else 'not configured')}>, "
            f"groq_proxy_url=<{('configured' if self.groq_proxy_url else 'not configured')}>, "
            f"gemini_proxy_url=<{('configured' if self.gemini_proxy_url else 'not configured')}>, "
            f"openai_transcription_endpoint={self.openai_transcription_endpoint!r}, "
            f"openai_responses_endpoint={self.openai_responses_endpoint!r}, "
            f"openrouter_chat_endpoint={self.openrouter_chat_endpoint!r}, "
            f"transcription_enabled={self.transcription_enabled!r}, "
            f"transcription_model={self.transcription_model!r}, "
            f"knowledge_enabled={self.knowledge_enabled!r}, "
            f"knowledge_model={self.knowledge_model!r}, "
            f"ocr_enabled={self.ocr_enabled!r}, "
            f"advanced_document_ai_enabled={self.advanced_document_ai_enabled!r}, "
            f"advanced_image_ai_enabled={self.advanced_image_ai_enabled!r}, "
            f"advanced_routing_version={self.advanced_routing_version!r}, "
            f"advanced_document_model={self.advanced_document_model!r}, "
            f"image_ai_model={self.image_ai_model!r}, "
            f"openai_images_endpoint={self.openai_images_endpoint!r}, "
            f"otel_enabled={self.otel_enabled!r}, "
            f"otel_endpoint=<{('configured' if self.otel_endpoint else 'not configured')}>, "
            f"otel_service_name={self.otel_service_name!r}, "
            f"telegram_request_timeout_seconds={self.telegram_request_timeout_seconds!r}, "
            f"telegram_user_rate_per_minute={self.telegram_user_rate_per_minute!r}, "
            f"telegram_user_rate_burst={self.telegram_user_rate_burst!r}, "
            f"telegram_global_rate_per_minute={self.telegram_global_rate_per_minute!r}, "
            f"telegram_global_rate_burst={self.telegram_global_rate_burst!r}, "
            f"telegram_update_concurrency={self.telegram_update_concurrency!r}, "
            f"durable_max_unfinished_per_user={self.durable_max_unfinished_per_user!r}, "
            f"telegram_common_enabled={self.telegram_common_enabled!r}, "
            f"telegram_file_intake_enabled={self.telegram_file_intake_enabled!r}, "
            f"billing_enabled={self.billing_enabled!r}, "
            f"video_enabled={self.video_enabled!r}, "
            f"audio_enabled={self.audio_enabled!r}, "
            f"image_enabled={self.image_enabled!r}, "
            f"image_max_pixels={self.image_max_pixels!r}, "
            f"image_max_output_bytes={self.image_max_output_bytes!r}, "
            f"document_enabled={self.document_enabled!r}, "
            f"document_max_pages={self.document_max_pages!r}, "
            f"document_max_inputs={self.document_max_inputs!r}, "
            f"document_max_output_bytes={self.document_max_output_bytes!r}, "
            f"telegram_upload_max_bytes={self.telegram_upload_max_bytes!r}, "
            f"http_download_max_bytes={self.http_download_max_bytes!r}, "
            f"minimum_free_disk_bytes={self.minimum_free_disk_bytes!r}"
            ")"
        )


def _parse_boolean(source: Mapping[str, str], key: str, *, default: bool) -> bool:
    raw = source.get(key)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{key} must be a boolean")


def _parse_positive_integer(source: Mapping[str, str], key: str, *, default: int) -> int:
    raw = source.get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigurationError(f"{key} must be a positive integer") from error
    if value <= 0:
        raise ConfigurationError(f"{key} must be a positive integer")
    return value


def _parse_optional_nonzero_integer(source: Mapping[str, str], key: str) -> int | None:
    raw = source.get(key, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigurationError(f"{key} must be a non-zero integer") from error
    if value == 0:
        raise ConfigurationError(f"{key} must be a non-zero integer")
    return value


def _parse_optional_proxy_url(source: Mapping[str, str], key: str) -> str | None:
    raw = source.get(key, "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ConfigurationError(f"{key} must be an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigurationError(f"{key} must not contain credentials")
    return raw.rstrip("/")


def load_settings(
    environ: Mapping[str, str] | None = None,
    *,
    require_telegram: bool = False,
) -> Settings:
    """Validate settings from an explicit mapping or the process environment."""
    source = os.environ if environ is None else environ
    raw_environment = source.get("DIVA_ENVIRONMENT", "development").strip().lower()
    raw_log_level = source.get("DIVA_LOG_LEVEL", "INFO").strip().upper()
    raw_data_dir = source.get("DIVA_DATA_DIR", "var").strip()
    raw_backup_dir = source.get(
        "DIVA_BACKUP_DIR", str(Path(raw_data_dir).parent / "backups")
    ).strip()
    raw_token = source.get("TELEGRAM_BOT_TOKEN", "").strip()
    raw_api_base_url = source.get("TELEGRAM_API_BASE_URL", "").strip()
    raw_local_files_root = source.get("TELEGRAM_LOCAL_FILES_ROOT", "").strip()
    raw_persona_sticker_id = source.get("DIVA_PERSONA_STICKER_ID", "").strip()
    media_proxy_url = _parse_optional_proxy_url(source, "MEDIA_PROXY_URL")
    raw_youtube_cookies_file = source.get("DIVA_YOUTUBE_COOKIES_FILE", "").strip()
    media_youtube_cookies_file = (
        Path(raw_youtube_cookies_file) if raw_youtube_cookies_file else None
    )
    if media_youtube_cookies_file is not None:
        if not media_youtube_cookies_file.is_absolute():
            raise ConfigurationError("DIVA_YOUTUBE_COOKIES_FILE must be an absolute path")
        if not media_youtube_cookies_file.is_file() or not os.access(
            media_youtube_cookies_file, os.R_OK | os.W_OK
        ):
            raise ConfigurationError("DIVA_YOUTUBE_COOKIES_FILE must be a readable, writable file")
    raw_openai_api_key = source.get("OPENAI_API_KEY", "").strip()
    raw_openrouter_api_key = source.get("OPENROUTER_API_KEY", "").strip()
    raw_groq_api_key = source.get("GROQ_API_KEY", "").strip()
    raw_gemini_api_key = source.get("GEMINI_API_KEY", "").strip()
    raw_cloudflare_api_token = source.get("CLOUDFLARE_API_TOKEN", "").strip()
    raw_cloudflare_account_id = source.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    raw_replicate_api_token = source.get("REPLICATE_API_TOKEN", "").strip()
    openai_proxy_url = _parse_optional_proxy_url(source, "OPENAI_PROXY_URL")
    openrouter_proxy_url = _parse_optional_proxy_url(source, "OPENROUTER_PROXY_URL")
    groq_proxy_url = _parse_optional_proxy_url(source, "GROQ_PROXY_URL")
    gemini_proxy_url = _parse_optional_proxy_url(source, "GEMINI_PROXY_URL")
    raw_openai_endpoint = source.get(
        "OPENAI_TRANSCRIPTION_ENDPOINT",
        "https://api.openai.com/v1/audio/transcriptions",
    ).strip()
    raw_responses_endpoint = source.get(
        "OPENAI_RESPONSES_ENDPOINT",
        "https://api.openai.com/v1/responses",
    ).strip()
    openrouter_chat_endpoint = source.get(
        "OPENROUTER_CHAT_ENDPOINT",
        "https://openrouter.ai/api/v1/chat/completions",
    ).strip()
    groq_transcription_endpoint = source.get(
        "GROQ_TRANSCRIPTION_ENDPOINT",
        "https://api.groq.com/openai/v1/audio/transcriptions",
    ).strip()
    groq_transcription_model = source.get(
        "DIVA_GROQ_TRANSCRIPTION_MODEL", "whisper-large-v3-turbo"
    ).strip()
    groq_chat_endpoint = source.get(
        "GROQ_CHAT_ENDPOINT", "https://api.groq.com/openai/v1/chat/completions"
    ).strip()
    gemini_chat_endpoint = source.get(
        "GEMINI_CHAT_ENDPOINT",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    ).strip()
    gemini_language_model = source.get("DIVA_GEMINI_LANGUAGE_MODEL", "gemini-3.8-flash").strip()
    openrouter_language_model = source.get(
        "DIVA_OPENROUTER_LANGUAGE_MODEL", "deepseek/deepseek-v4.1-flash"
    ).strip()
    groq_language_model = source.get("DIVA_GROQ_LANGUAGE_MODEL", "openai/gpt-oss-20b").strip()
    cloudflare_language_model = source.get(
        "DIVA_CLOUDFLARE_LANGUAGE_MODEL", "@cf/openai/gpt-oss-20b"
    ).strip()
    cloudflare_image_model = source.get(
        "DIVA_CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"
    ).strip()
    transcription_enabled = _parse_boolean(
        source,
        "DIVA_TRANSCRIPTION_ENABLED",
        default=False,
    )
    transcription_model = source.get("DIVA_TRANSCRIPTION_MODEL", "whisper-1").strip()
    knowledge_enabled = _parse_boolean(source, "DIVA_KNOWLEDGE_ENABLED", default=False)
    primary_language_model = (
        openrouter_language_model if raw_openrouter_api_key else gemini_language_model
    )
    knowledge_model = source.get("DIVA_KNOWLEDGE_MODEL", primary_language_model).strip()
    ocr_enabled = _parse_boolean(source, "DIVA_OCR_ENABLED", default=False)
    document_ai_enabled = _parse_boolean(source, "DIVA_ADVANCED_DOCUMENT_AI_ENABLED", default=False)
    image_ai_enabled = _parse_boolean(source, "DIVA_ADVANCED_IMAGE_AI_ENABLED", default=False)
    advanced_routing_version = source.get("DIVA_ADVANCED_ROUTING_VERSION", "advanced-v1").strip()
    advanced_document_model = source.get(
        "DIVA_ADVANCED_DOCUMENT_MODEL", primary_language_model
    ).strip()
    image_ai_model = source.get("DIVA_IMAGE_AI_MODEL", "replicate:auto").strip()
    replicate_generation_model = source.get(
        "DIVA_REPLICATE_GENERATION_MODEL", "black-forest-labs/flux-schnell"
    ).strip()
    replicate_edit_model = source.get("DIVA_REPLICATE_EDIT_MODEL", "google/nano-banana").strip()
    openai_images_endpoint = source.get(
        "OPENAI_IMAGES_ENDPOINT", "https://api.openai.com/v1/images"
    ).strip()
    otel_enabled = _parse_boolean(source, "DIVA_OTEL_ENABLED", default=False)
    otel_endpoint = source.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    otel_service_name = source.get("OTEL_SERVICE_NAME", "diva-ai").strip()

    if raw_environment not in _ENVIRONMENTS:
        choices = ", ".join(sorted(_ENVIRONMENTS))
        raise ConfigurationError(f"DIVA_ENVIRONMENT must be one of: {choices}")
    if raw_log_level not in _LOG_LEVELS:
        choices = ", ".join(sorted(_LOG_LEVELS))
        raise ConfigurationError(f"DIVA_LOG_LEVEL must be one of: {choices}")
    if not raw_data_dir:
        raise ConfigurationError("DIVA_DATA_DIR must not be empty")
    if "\x00" in raw_data_dir:
        raise ConfigurationError("DIVA_DATA_DIR contains an invalid null byte")
    if not raw_backup_dir or "\x00" in raw_backup_dir:
        raise ConfigurationError("DIVA_BACKUP_DIR must be a valid non-empty path")
    if require_telegram and not raw_token:
        raise ConfigurationError("TELEGRAM_BOT_TOKEN is required for Telegram startup")
    if raw_api_base_url:
        parsed_api_url = urlsplit(raw_api_base_url)
        if parsed_api_url.scheme not in {"http", "https"} or parsed_api_url.hostname is None:
            raise ConfigurationError("TELEGRAM_API_BASE_URL must be an absolute HTTP(S) URL")
        if parsed_api_url.username is not None or parsed_api_url.password is not None:
            raise ConfigurationError("TELEGRAM_API_BASE_URL must not contain credentials")
    if "\x00" in raw_local_files_root:
        raise ConfigurationError("TELEGRAM_LOCAL_FILES_ROOT contains an invalid null byte")
    if raw_local_files_root and not raw_api_base_url:
        raise ConfigurationError("TELEGRAM_LOCAL_FILES_ROOT requires TELEGRAM_API_BASE_URL")
    if raw_local_files_root and not Path(raw_local_files_root).is_absolute():
        raise ConfigurationError("TELEGRAM_LOCAL_FILES_ROOT must be an absolute path")
    if any(character in raw_persona_sticker_id for character in ("\x00", "\r", "\n")):
        raise ConfigurationError("DIVA_PERSONA_STICKER_ID contains invalid control characters")
    parsed_openai_url = urlsplit(raw_openai_endpoint)
    if parsed_openai_url.scheme not in {"http", "https"} or parsed_openai_url.hostname is None:
        raise ConfigurationError("OPENAI_TRANSCRIPTION_ENDPOINT must be an absolute HTTP(S) URL")
    if parsed_openai_url.username is not None or parsed_openai_url.password is not None:
        raise ConfigurationError("OPENAI_TRANSCRIPTION_ENDPOINT must not contain credentials")
    parsed_responses_url = urlsplit(raw_responses_endpoint)
    if (
        parsed_responses_url.scheme not in {"http", "https"}
        or parsed_responses_url.hostname is None
    ):
        raise ConfigurationError("OPENAI_RESPONSES_ENDPOINT must be an absolute HTTP(S) URL")
    if parsed_responses_url.username is not None or parsed_responses_url.password is not None:
        raise ConfigurationError("OPENAI_RESPONSES_ENDPOINT must not contain credentials")
    parsed_openrouter_url = urlsplit(openrouter_chat_endpoint)
    if (
        parsed_openrouter_url.scheme not in {"http", "https"}
        or parsed_openrouter_url.hostname is None
    ):
        raise ConfigurationError("OPENROUTER_CHAT_ENDPOINT must be an absolute HTTP(S) URL")
    if parsed_openrouter_url.username is not None or parsed_openrouter_url.password is not None:
        raise ConfigurationError("OPENROUTER_CHAT_ENDPOINT must not contain credentials")
    if transcription_enabled and not (raw_groq_api_key or raw_openai_api_key):
        raise ConfigurationError(
            "GROQ_API_KEY or OPENAI_API_KEY is required when transcription is enabled"
        )
    if (knowledge_enabled or document_ai_enabled) and not any(
        (
            raw_openrouter_api_key,
            raw_gemini_api_key,
            raw_groq_api_key,
            raw_cloudflare_api_token,
            raw_openai_api_key,
        )
    ):
        raise ConfigurationError(
            "Gemini, Groq, Cloudflare or OpenAI credentials are required for language AI"
        )
    if image_ai_enabled and not (
        raw_cloudflare_api_token or raw_replicate_api_token or raw_openai_api_key
    ):
        raise ConfigurationError(
            "Cloudflare, Replicate or OpenAI credentials are required when image AI is enabled"
        )
    if bool(raw_cloudflare_api_token) != bool(raw_cloudflare_account_id):
        raise ConfigurationError(
            "CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID must be configured together"
        )
    if not transcription_model:
        raise ConfigurationError("DIVA_TRANSCRIPTION_MODEL must not be empty")
    if not groq_transcription_model:
        raise ConfigurationError("DIVA_GROQ_TRANSCRIPTION_MODEL must not be empty")
    if not knowledge_model:
        raise ConfigurationError("DIVA_KNOWLEDGE_MODEL must not be empty")
    if not advanced_routing_version:
        raise ConfigurationError("DIVA_ADVANCED_ROUTING_VERSION must not be empty")
    if not advanced_document_model:
        raise ConfigurationError("DIVA_ADVANCED_DOCUMENT_MODEL must not be empty")
    if not image_ai_model:
        raise ConfigurationError("DIVA_IMAGE_AI_MODEL must not be empty")
    for key, value in (
        ("DIVA_OPENROUTER_LANGUAGE_MODEL", openrouter_language_model),
        ("DIVA_GEMINI_LANGUAGE_MODEL", gemini_language_model),
        ("DIVA_GROQ_LANGUAGE_MODEL", groq_language_model),
        ("DIVA_CLOUDFLARE_LANGUAGE_MODEL", cloudflare_language_model),
        ("DIVA_CLOUDFLARE_IMAGE_MODEL", cloudflare_image_model),
        ("DIVA_REPLICATE_GENERATION_MODEL", replicate_generation_model),
        ("DIVA_REPLICATE_EDIT_MODEL", replicate_edit_model),
    ):
        if not value:
            raise ConfigurationError(f"{key} must not be empty")
    for key, value in (
        ("GROQ_TRANSCRIPTION_ENDPOINT", groq_transcription_endpoint),
        ("GROQ_CHAT_ENDPOINT", groq_chat_endpoint),
        ("GEMINI_CHAT_ENDPOINT", gemini_chat_endpoint),
    ):
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
            raise ConfigurationError(f"{key} must be an absolute HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ConfigurationError(f"{key} must not contain credentials")
    parsed_images_url = urlsplit(openai_images_endpoint)
    if parsed_images_url.scheme not in {"http", "https"} or parsed_images_url.hostname is None:
        raise ConfigurationError("OPENAI_IMAGES_ENDPOINT must be an absolute HTTP(S) URL")
    if parsed_images_url.username is not None or parsed_images_url.password is not None:
        raise ConfigurationError("OPENAI_IMAGES_ENDPOINT must not contain credentials")
    if otel_enabled and not otel_endpoint:
        raise ConfigurationError(
            "OTEL_EXPORTER_OTLP_ENDPOINT is required when telemetry is enabled"
        )
    if otel_endpoint:
        parsed_otel_url = urlsplit(otel_endpoint)
        if parsed_otel_url.scheme not in {"http", "https"} or parsed_otel_url.hostname is None:
            raise ConfigurationError("OTEL_EXPORTER_OTLP_ENDPOINT must be an absolute HTTP(S) URL")
        if parsed_otel_url.username is not None or parsed_otel_url.password is not None:
            raise ConfigurationError("OTEL_EXPORTER_OTLP_ENDPOINT must not contain credentials")
    if not otel_service_name:
        raise ConfigurationError("OTEL_SERVICE_NAME must not be empty")

    return Settings(
        environment=cast(Environment, raw_environment),
        data_dir=Path(raw_data_dir),
        log_level=cast(LogLevel, raw_log_level),
        telegram_bot_token=raw_token or None,
        telegram_support_chat_id=_parse_optional_nonzero_integer(
            source,
            "DIVA_TELEGRAM_SUPPORT_CHAT_ID",
        ),
        backup_dir=Path(raw_backup_dir),
        telegram_api_base_url=raw_api_base_url.rstrip("/") or None,
        telegram_local_files_root=Path(raw_local_files_root) if raw_local_files_root else None,
        telegram_persona_sticker_id=raw_persona_sticker_id or None,
        media_proxy_url=media_proxy_url,
        media_youtube_cookies_file=media_youtube_cookies_file,
        media_use_aria2c=_parse_boolean(source, "DIVA_MEDIA_USE_ARIA2C", default=True),
        openai_api_key=raw_openai_api_key or None,
        openrouter_api_key=raw_openrouter_api_key or None,
        groq_api_key=raw_groq_api_key or None,
        gemini_api_key=raw_gemini_api_key or None,
        cloudflare_api_token=raw_cloudflare_api_token or None,
        cloudflare_account_id=raw_cloudflare_account_id or None,
        replicate_api_token=raw_replicate_api_token or None,
        openai_proxy_url=openai_proxy_url,
        openrouter_proxy_url=openrouter_proxy_url,
        groq_proxy_url=groq_proxy_url,
        gemini_proxy_url=gemini_proxy_url,
        openai_transcription_endpoint=raw_openai_endpoint,
        groq_transcription_endpoint=groq_transcription_endpoint,
        groq_transcription_model=groq_transcription_model,
        openai_responses_endpoint=raw_responses_endpoint,
        openrouter_chat_endpoint=openrouter_chat_endpoint,
        groq_chat_endpoint=groq_chat_endpoint,
        gemini_chat_endpoint=gemini_chat_endpoint,
        openrouter_language_model=openrouter_language_model,
        gemini_language_model=gemini_language_model,
        groq_language_model=groq_language_model,
        cloudflare_language_model=cloudflare_language_model,
        cloudflare_image_model=cloudflare_image_model,
        transcription_enabled=transcription_enabled,
        transcription_model=transcription_model,
        knowledge_enabled=knowledge_enabled,
        knowledge_model=knowledge_model,
        ocr_enabled=ocr_enabled,
        advanced_document_ai_enabled=document_ai_enabled,
        advanced_image_ai_enabled=image_ai_enabled,
        advanced_routing_version=advanced_routing_version,
        advanced_document_model=advanced_document_model,
        image_ai_model=image_ai_model,
        replicate_generation_model=replicate_generation_model,
        replicate_edit_model=replicate_edit_model,
        openai_images_endpoint=openai_images_endpoint.rstrip("/"),
        otel_enabled=otel_enabled,
        otel_endpoint=otel_endpoint.rstrip("/") or None,
        otel_service_name=otel_service_name,
        telegram_request_timeout_seconds=_parse_positive_integer(
            source,
            "TELEGRAM_REQUEST_TIMEOUT_SECONDS",
            default=60,
        ),
        telegram_user_rate_per_minute=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_USER_RATE_PER_MINUTE",
            default=60,
        ),
        telegram_user_rate_burst=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_USER_RATE_BURST",
            default=10,
        ),
        telegram_global_rate_per_minute=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_GLOBAL_RATE_PER_MINUTE",
            default=1_200,
        ),
        telegram_global_rate_burst=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_GLOBAL_RATE_BURST",
            default=100,
        ),
        telegram_update_concurrency=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_UPDATE_CONCURRENCY",
            default=32,
        ),
        durable_max_unfinished_per_user=_parse_positive_integer(
            source,
            "DIVA_MAX_UNFINISHED_OPERATIONS_PER_USER",
            default=2,
        ),
        telegram_common_enabled=_parse_boolean(
            source,
            "DIVA_TELEGRAM_COMMON_ENABLED",
            default=True,
        ),
        telegram_file_intake_enabled=_parse_boolean(
            source,
            "DIVA_TELEGRAM_FILE_INTAKE_ENABLED",
            default=True,
        ),
        billing_enabled=_parse_boolean(source, "DIVA_BILLING_ENABLED", default=False),
        video_enabled=_parse_boolean(source, "DIVA_VIDEO_ENABLED", default=True),
        audio_enabled=_parse_boolean(source, "DIVA_AUDIO_ENABLED", default=True),
        image_enabled=_parse_boolean(source, "DIVA_IMAGE_ENABLED", default=True),
        image_max_pixels=_parse_positive_integer(
            source,
            "DIVA_IMAGE_MAX_PIXELS",
            default=40_000_000,
        ),
        image_max_output_bytes=_parse_positive_integer(
            source,
            "DIVA_IMAGE_MAX_OUTPUT_BYTES",
            default=100 * 1024 * 1024,
        ),
        document_enabled=_parse_boolean(source, "DIVA_DOCUMENT_ENABLED", default=True),
        document_max_pages=_parse_positive_integer(
            source,
            "DIVA_DOCUMENT_MAX_PAGES",
            default=500,
        ),
        document_max_inputs=_parse_positive_integer(
            source,
            "DIVA_DOCUMENT_MAX_INPUTS",
            default=20,
        ),
        document_max_output_bytes=_parse_positive_integer(
            source,
            "DIVA_DOCUMENT_MAX_OUTPUT_BYTES",
            default=200 * 1024 * 1024,
        ),
        telegram_upload_max_bytes=_parse_positive_integer(
            source,
            "DIVA_TELEGRAM_UPLOAD_MAX_BYTES",
            default=100 * 1024 * 1024,
        ),
        http_download_max_bytes=_parse_positive_integer(
            source,
            "DIVA_HTTP_DOWNLOAD_MAX_BYTES",
            default=500 * 1024 * 1024,
        ),
        minimum_free_disk_bytes=_parse_positive_integer(
            source,
            "DIVA_MINIMUM_FREE_DISK_BYTES",
            default=5 * 1024 * 1024 * 1024,
        ),
    )
