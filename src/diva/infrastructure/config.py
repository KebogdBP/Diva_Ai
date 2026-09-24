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
    backup_dir: Path = Path("backups")
    telegram_api_base_url: str | None = None
    telegram_local_files_root: Path | None = None
    media_proxy_url: str | None = None
    openai_api_key: str | None = None
    openai_proxy_url: str | None = None
    groq_proxy_url: str | None = None
    gemini_proxy_url: str | None = None
    openai_transcription_endpoint: str = "https://api.openai.com/v1/audio/transcriptions"
    openai_responses_endpoint: str = "https://api.openai.com/v1/responses"
    transcription_enabled: bool = False
    transcription_model: str = "whisper-1"
    knowledge_enabled: bool = False
    knowledge_model: str = "gpt-6-luna"
    ocr_enabled: bool = False
    advanced_document_ai_enabled: bool = False
    advanced_image_ai_enabled: bool = False
    advanced_routing_version: str = "advanced-v1"
    advanced_document_model: str = "gpt-6-luna"
    image_ai_model: str = "gpt-image-2.5-sunburst"
    openai_images_endpoint: str = "https://api.openai.com/v1/images"
    otel_enabled: bool = False
    otel_endpoint: str | None = None
    otel_service_name: str = "diva-ai"
    telegram_request_timeout_seconds: int = 60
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
        return (
            "Settings("
            f"environment={self.environment!r}, "
            f"data_dir={self.data_dir!r}, "
            f"log_level={self.log_level!r}, "
            f"telegram_bot_token=<{token_state}>, "
            f"backup_dir={self.backup_dir!r}, "
            f"telegram_api_base_url=<{api_state}>, "
            "telegram_local_files_root="
            f"<{('configured' if self.telegram_local_files_root else 'not configured')}>, "
            f"media_proxy_url=<{('configured' if self.media_proxy_url else 'not configured')}>, "
            f"openai_api_key=<{openai_state}>, "
            f"openai_proxy_url=<{('configured' if self.openai_proxy_url else 'not configured')}>, "
            f"groq_proxy_url=<{('configured' if self.groq_proxy_url else 'not configured')}>, "
            f"gemini_proxy_url=<{('configured' if self.gemini_proxy_url else 'not configured')}>, "
            f"openai_transcription_endpoint={self.openai_transcription_endpoint!r}, "
            f"openai_responses_endpoint={self.openai_responses_endpoint!r}, "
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
    media_proxy_url = _parse_optional_proxy_url(source, "MEDIA_PROXY_URL")
    raw_openai_api_key = source.get("OPENAI_API_KEY", "").strip()
    openai_proxy_url = _parse_optional_proxy_url(source, "OPENAI_PROXY_URL")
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
    transcription_enabled = _parse_boolean(
        source,
        "DIVA_TRANSCRIPTION_ENABLED",
        default=False,
    )
    transcription_model = source.get("DIVA_TRANSCRIPTION_MODEL", "whisper-1").strip()
    knowledge_enabled = _parse_boolean(source, "DIVA_KNOWLEDGE_ENABLED", default=False)
    knowledge_model = source.get("DIVA_KNOWLEDGE_MODEL", "gpt-6-luna").strip()
    ocr_enabled = _parse_boolean(source, "DIVA_OCR_ENABLED", default=False)
    document_ai_enabled = _parse_boolean(source, "DIVA_ADVANCED_DOCUMENT_AI_ENABLED", default=False)
    image_ai_enabled = _parse_boolean(source, "DIVA_ADVANCED_IMAGE_AI_ENABLED", default=False)
    advanced_routing_version = source.get("DIVA_ADVANCED_ROUTING_VERSION", "advanced-v1").strip()
    advanced_document_model = source.get("DIVA_ADVANCED_DOCUMENT_MODEL", "gpt-6-luna").strip()
    image_ai_model = source.get("DIVA_IMAGE_AI_MODEL", "gpt-image-2.5-sunburst").strip()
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
    if (
        transcription_enabled or knowledge_enabled or document_ai_enabled or image_ai_enabled
    ) and not raw_openai_api_key:
        raise ConfigurationError("OPENAI_API_KEY is required when OpenAI features are enabled")
    if not transcription_model:
        raise ConfigurationError("DIVA_TRANSCRIPTION_MODEL must not be empty")
    if transcription_enabled and transcription_model != "whisper-1":
        raise ConfigurationError("DIVA_TRANSCRIPTION_MODEL must be whisper-1")
    if not knowledge_model:
        raise ConfigurationError("DIVA_KNOWLEDGE_MODEL must not be empty")
    if not advanced_routing_version:
        raise ConfigurationError("DIVA_ADVANCED_ROUTING_VERSION must not be empty")
    if not advanced_document_model:
        raise ConfigurationError("DIVA_ADVANCED_DOCUMENT_MODEL must not be empty")
    if not image_ai_model:
        raise ConfigurationError("DIVA_IMAGE_AI_MODEL must not be empty")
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
        backup_dir=Path(raw_backup_dir),
        telegram_api_base_url=raw_api_base_url.rstrip("/") or None,
        telegram_local_files_root=Path(raw_local_files_root) if raw_local_files_root else None,
        media_proxy_url=media_proxy_url,
        openai_api_key=raw_openai_api_key or None,
        openai_proxy_url=openai_proxy_url,
        groq_proxy_url=groq_proxy_url,
        gemini_proxy_url=gemini_proxy_url,
        openai_transcription_endpoint=raw_openai_endpoint,
        openai_responses_endpoint=raw_responses_endpoint,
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
        openai_images_endpoint=openai_images_endpoint.rstrip("/"),
        otel_enabled=otel_enabled,
        otel_endpoint=otel_endpoint.rstrip("/") or None,
        otel_service_name=otel_service_name,
        telegram_request_timeout_seconds=_parse_positive_integer(
            source,
            "TELEGRAM_REQUEST_TIMEOUT_SECONDS",
            default=60,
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
