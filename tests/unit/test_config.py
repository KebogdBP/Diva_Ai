from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.infrastructure.config import ConfigurationError, Settings, load_settings


def test_load_settings_uses_safe_defaults() -> None:
    settings = load_settings({})

    assert settings.environment == "development"
    assert settings.data_dir.as_posix() == "var"
    assert settings.backup_dir.as_posix() == "backups"
    assert settings.log_level == "INFO"
    assert settings.telegram_bot_token is None
    assert settings.telegram_support_chat_id is None
    assert settings.telegram_api_base_url is None
    assert settings.telegram_local_files_root is None
    assert settings.telegram_persona_sticker_id is None
    assert settings.media_proxy_url is None
    assert settings.media_youtube_cookies_file is None
    assert settings.media_use_aria2c is True
    assert settings.openai_api_key is None
    assert settings.openrouter_api_key is None
    assert settings.openai_proxy_url is None
    assert settings.openrouter_proxy_url is None
    assert settings.groq_proxy_url is None
    assert settings.gemini_proxy_url is None
    assert settings.openai_responses_endpoint == "https://api.openai.com/v1/responses"
    assert settings.openrouter_chat_endpoint == "https://openrouter.ai/api/v1/chat/completions"
    assert settings.openrouter_language_model == "deepseek/deepseek-v4.1-flash"
    assert settings.transcription_enabled is False
    assert settings.transcription_model == "whisper-1"
    assert settings.knowledge_enabled is False
    assert settings.knowledge_model == "gemini-3.8-flash"
    assert settings.ocr_enabled is False
    assert settings.advanced_document_ai_enabled is False
    assert settings.advanced_image_ai_enabled is False
    assert settings.advanced_routing_version == "advanced-v1"
    assert settings.advanced_document_model == "gemini-3.8-flash"
    assert settings.image_ai_model == "replicate:auto"
    assert settings.openai_images_endpoint == "https://api.openai.com/v1/images"
    assert settings.otel_enabled is False
    assert settings.otel_endpoint is None
    assert settings.otel_service_name == "diva-ai"
    assert settings.telegram_request_timeout_seconds == 60
    assert settings.telegram_user_rate_per_minute == 60
    assert settings.telegram_user_rate_burst == 10
    assert settings.telegram_global_rate_per_minute == 1_200
    assert settings.telegram_global_rate_burst == 100
    assert settings.telegram_update_concurrency == 32
    assert settings.durable_max_unfinished_per_user == 2
    assert settings.telegram_common_enabled is True
    assert settings.telegram_file_intake_enabled is True
    assert settings.billing_enabled is False
    assert settings.video_enabled is True
    assert settings.audio_enabled is True
    assert settings.image_enabled is True
    assert settings.image_max_pixels == 40_000_000
    assert settings.image_max_output_bytes == 100 * 1024 * 1024
    assert settings.document_enabled is True
    assert settings.document_max_pages == 500
    assert settings.document_max_inputs == 20
    assert settings.document_max_output_bytes == 200 * 1024 * 1024
    assert settings.telegram_upload_max_bytes == 100 * 1024 * 1024
    assert settings.http_download_max_bytes == 500 * 1024 * 1024
    assert settings.minimum_free_disk_bytes == 5 * 1024 * 1024 * 1024


def test_youtube_cookie_file_requires_an_existing_writable_absolute_path(tmp_path) -> None:
    cookie_file = tmp_path / "youtube-cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n")
    settings = load_settings({"DIVA_YOUTUBE_COOKIES_FILE": f" {cookie_file} "})
    assert settings.media_youtube_cookies_file == cookie_file

    with pytest.raises(ConfigurationError, match="absolute path"):
        load_settings({"DIVA_YOUTUBE_COOKIES_FILE": "cookies.txt"})
    with pytest.raises(ConfigurationError, match="readable, writable file"):
        load_settings({"DIVA_YOUTUBE_COOKIES_FILE": str(tmp_path / "missing.txt")})


def test_load_settings_normalizes_values() -> None:
    settings = load_settings(
        {
            "DIVA_ENVIRONMENT": " Production ",
            "DIVA_DATA_DIR": "/srv/apps/diva-ai/var",
            "DIVA_BACKUP_DIR": "/srv/apps/diva-ai/backups",
            "DIVA_LOG_LEVEL": "warning",
            "TELEGRAM_BOT_TOKEN": " secret-value ",
            "DIVA_TELEGRAM_SUPPORT_CHAT_ID": " 777 ",
            "TELEGRAM_API_BASE_URL": " http://127.0.0.1:8081/ ",
            "TELEGRAM_LOCAL_FILES_ROOT": " /srv/telegram-files ",
            "DIVA_PERSONA_STICKER_ID": " diva-sticker-file-id ",
            "MEDIA_PROXY_URL": " http://127.0.0.1:10811/ ",
            "DIVA_MEDIA_USE_ARIA2C": " false ",
            "TELEGRAM_REQUEST_TIMEOUT_SECONDS": "90",
            "DIVA_TELEGRAM_USER_RATE_PER_MINUTE": "30",
            "DIVA_TELEGRAM_USER_RATE_BURST": "5",
            "DIVA_TELEGRAM_GLOBAL_RATE_PER_MINUTE": "600",
            "DIVA_TELEGRAM_GLOBAL_RATE_BURST": "50",
            "DIVA_TELEGRAM_UPDATE_CONCURRENCY": "16",
            "DIVA_MAX_UNFINISHED_OPERATIONS_PER_USER": "7",
            "OPENAI_API_KEY": " openai-secret ",
            "OPENROUTER_API_KEY": " openrouter-secret ",
            "OPENAI_PROXY_URL": " http://127.0.0.1:10811/ ",
            "OPENROUTER_PROXY_URL": " http://127.0.0.1:10812/ ",
            "GROQ_PROXY_URL": " http://127.0.0.1:10811/ ",
            "GEMINI_PROXY_URL": " http://127.0.0.1:10811/ ",
            "OPENAI_TRANSCRIPTION_ENDPOINT": " http://localhost:9000/transcribe ",
            "OPENAI_RESPONSES_ENDPOINT": " http://localhost:9001/responses ",
            "OPENROUTER_CHAT_ENDPOINT": " http://localhost:9003/chat/completions ",
            "DIVA_OPENROUTER_LANGUAGE_MODEL": " deepseek/test-model ",
            "DIVA_TRANSCRIPTION_ENABLED": "yes",
            "DIVA_KNOWLEDGE_ENABLED": "on",
            "DIVA_KNOWLEDGE_MODEL": " custom-model ",
            "DIVA_OCR_ENABLED": "yes",
            "DIVA_ADVANCED_DOCUMENT_AI_ENABLED": "on",
            "DIVA_ADVANCED_IMAGE_AI_ENABLED": "true",
            "DIVA_ADVANCED_ROUTING_VERSION": " routes-v2 ",
            "DIVA_ADVANCED_DOCUMENT_MODEL": " doc-model ",
            "DIVA_IMAGE_AI_MODEL": " image-model ",
            "OPENAI_IMAGES_ENDPOINT": " http://localhost:9002/v1/images/ ",
            "DIVA_OTEL_ENABLED": "true",
            "OTEL_EXPORTER_OTLP_ENDPOINT": " http://localhost:4318/ ",
            "OTEL_SERVICE_NAME": " diva-ai-test ",
            "DIVA_TELEGRAM_COMMON_ENABLED": "off",
            "DIVA_TELEGRAM_FILE_INTAKE_ENABLED": "no",
            "DIVA_BILLING_ENABLED": "yes",
            "DIVA_VIDEO_ENABLED": "false",
            "DIVA_AUDIO_ENABLED": "off",
            "DIVA_IMAGE_ENABLED": "no",
            "DIVA_IMAGE_MAX_PIXELS": "4000",
            "DIVA_IMAGE_MAX_OUTPUT_BYTES": "5000",
            "DIVA_DOCUMENT_ENABLED": "off",
            "DIVA_DOCUMENT_MAX_PAGES": "50",
            "DIVA_DOCUMENT_MAX_INPUTS": "5",
            "DIVA_DOCUMENT_MAX_OUTPUT_BYTES": "6000",
            "DIVA_TELEGRAM_UPLOAD_MAX_BYTES": "1000",
            "DIVA_HTTP_DOWNLOAD_MAX_BYTES": "2000",
            "DIVA_MINIMUM_FREE_DISK_BYTES": "3000",
        }
    )

    assert settings.environment == "production"
    assert settings.data_dir.as_posix() == "/srv/apps/diva-ai/var"
    assert settings.backup_dir.as_posix() == "/srv/apps/diva-ai/backups"
    assert settings.log_level == "WARNING"
    assert settings.telegram_bot_token == "secret-value"  # noqa: S105 - inert test fixture
    assert settings.telegram_support_chat_id == 777
    assert settings.telegram_api_base_url == "http://127.0.0.1:8081"
    assert settings.telegram_local_files_root is not None
    assert settings.telegram_local_files_root.as_posix() == "/srv/telegram-files"
    assert settings.telegram_persona_sticker_id == "diva-sticker-file-id"
    assert settings.media_proxy_url == "http://127.0.0.1:10811"
    assert settings.media_use_aria2c is False
    assert settings.telegram_request_timeout_seconds == 90
    assert settings.telegram_user_rate_per_minute == 30
    assert settings.telegram_user_rate_burst == 5
    assert settings.telegram_global_rate_per_minute == 600
    assert settings.telegram_global_rate_burst == 50
    assert settings.telegram_update_concurrency == 16
    assert settings.durable_max_unfinished_per_user == 7
    assert settings.openai_api_key == "openai-secret"
    assert settings.openrouter_api_key == "openrouter-secret"
    assert settings.openai_proxy_url == "http://127.0.0.1:10811"
    assert settings.openrouter_proxy_url == "http://127.0.0.1:10812"
    assert settings.groq_proxy_url == "http://127.0.0.1:10811"
    assert settings.gemini_proxy_url == "http://127.0.0.1:10811"
    assert settings.openai_transcription_endpoint == "http://localhost:9000/transcribe"
    assert settings.openai_responses_endpoint == "http://localhost:9001/responses"
    assert settings.openrouter_chat_endpoint == "http://localhost:9003/chat/completions"
    assert settings.openrouter_language_model == "deepseek/test-model"
    assert settings.transcription_enabled is True
    assert settings.knowledge_enabled is True
    assert settings.knowledge_model == "custom-model"
    assert settings.ocr_enabled is True
    assert settings.advanced_document_ai_enabled is True
    assert settings.advanced_image_ai_enabled is True
    assert settings.advanced_routing_version == "routes-v2"
    assert settings.advanced_document_model == "doc-model"
    assert settings.image_ai_model == "image-model"
    assert settings.openai_images_endpoint == "http://localhost:9002/v1/images"
    assert settings.otel_enabled is True
    assert settings.otel_endpoint == "http://localhost:4318"
    assert settings.otel_service_name == "diva-ai-test"
    assert settings.telegram_common_enabled is False
    assert settings.telegram_file_intake_enabled is False
    assert settings.billing_enabled is True
    assert settings.video_enabled is False
    assert settings.audio_enabled is False
    assert settings.image_enabled is False
    assert settings.image_max_pixels == 4000
    assert settings.image_max_output_bytes == 5000
    assert settings.document_enabled is False
    assert settings.document_max_pages == 50
    assert settings.document_max_inputs == 5
    assert settings.document_max_output_bytes == 6000
    assert settings.telegram_upload_max_bytes == 1000
    assert settings.http_download_max_bytes == 2000
    assert settings.minimum_free_disk_bytes == 3000


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("DIVA_ENVIRONMENT", "staging", "DIVA_ENVIRONMENT"),
        ("DIVA_LOG_LEVEL", "TRACE", "DIVA_LOG_LEVEL"),
        ("DIVA_DATA_DIR", "  ", "DIVA_DATA_DIR"),
        ("DIVA_DATA_DIR", "bad\x00path", "null byte"),
        ("DIVA_BACKUP_DIR", " ", "valid non-empty path"),
        ("DIVA_TELEGRAM_COMMON_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_TELEGRAM_FILE_INTAKE_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_BILLING_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_VIDEO_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_AUDIO_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_IMAGE_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_DOCUMENT_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_TRANSCRIPTION_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_KNOWLEDGE_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_OCR_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_ADVANCED_DOCUMENT_AI_ENABLED", "sometimes", "must be a boolean"),
        ("DIVA_ADVANCED_IMAGE_AI_ENABLED", "sometimes", "must be a boolean"),
        ("TELEGRAM_API_BASE_URL", "localhost:8081", "absolute HTTP"),
        ("TELEGRAM_API_BASE_URL", "http://user:pass@localhost", "credentials"),
        ("TELEGRAM_LOCAL_FILES_ROOT", "bad\x00path", "null byte"),
        ("TELEGRAM_LOCAL_FILES_ROOT", "relative/path", "requires TELEGRAM_API_BASE_URL"),
        ("MEDIA_PROXY_URL", "localhost:10811", "absolute HTTP"),
        ("MEDIA_PROXY_URL", "http://user:pass@localhost", "credentials"),
        ("TELEGRAM_REQUEST_TIMEOUT_SECONDS", "0", "positive integer"),
        ("DIVA_TELEGRAM_USER_RATE_PER_MINUTE", "0", "positive integer"),
        ("DIVA_TELEGRAM_USER_RATE_BURST", "-1", "positive integer"),
        ("DIVA_TELEGRAM_GLOBAL_RATE_PER_MINUTE", "invalid", "positive integer"),
        ("DIVA_TELEGRAM_GLOBAL_RATE_BURST", "0", "positive integer"),
        ("DIVA_TELEGRAM_UPDATE_CONCURRENCY", "0", "positive integer"),
        ("DIVA_MAX_UNFINISHED_OPERATIONS_PER_USER", "0", "positive integer"),
        ("OPENAI_TRANSCRIPTION_ENDPOINT", "localhost", "absolute HTTP"),
        ("OPENAI_TRANSCRIPTION_ENDPOINT", "http://u:p@localhost", "credentials"),
        ("OPENAI_RESPONSES_ENDPOINT", "localhost", "absolute HTTP"),
        ("OPENAI_RESPONSES_ENDPOINT", "http://u:p@localhost", "credentials"),
        ("OPENROUTER_CHAT_ENDPOINT", "localhost", "absolute HTTP"),
        ("OPENROUTER_CHAT_ENDPOINT", "http://u:p@localhost", "credentials"),
        ("DIVA_TRANSCRIPTION_MODEL", " ", "must not be empty"),
        ("DIVA_KNOWLEDGE_MODEL", " ", "must not be empty"),
        ("DIVA_ADVANCED_ROUTING_VERSION", " ", "must not be empty"),
        ("DIVA_ADVANCED_DOCUMENT_MODEL", " ", "must not be empty"),
        ("DIVA_OPENROUTER_LANGUAGE_MODEL", " ", "must not be empty"),
        ("DIVA_IMAGE_AI_MODEL", " ", "must not be empty"),
        ("OPENAI_IMAGES_ENDPOINT", "localhost", "absolute HTTP"),
        ("OPENAI_IMAGES_ENDPOINT", "http://u:p@localhost", "credentials"),
        ("OPENAI_PROXY_URL", "localhost:10811", "absolute HTTP"),
        ("OPENROUTER_PROXY_URL", "localhost:10811", "absolute HTTP"),
        ("GROQ_PROXY_URL", "http://u:p@localhost", "credentials"),
        ("GEMINI_PROXY_URL", "socks5://localhost:10811", "absolute HTTP"),
        ("DIVA_OTEL_ENABLED", "sometimes", "must be a boolean"),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", "localhost:4318", "absolute HTTP"),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", "http://u:p@localhost", "credentials"),
        ("OTEL_SERVICE_NAME", " ", "must not be empty"),
        ("DIVA_TELEGRAM_UPLOAD_MAX_BYTES", "0", "positive integer"),
        ("DIVA_HTTP_DOWNLOAD_MAX_BYTES", "-1", "positive integer"),
        ("DIVA_MINIMUM_FREE_DISK_BYTES", "invalid", "positive integer"),
        ("DIVA_IMAGE_MAX_PIXELS", "0", "positive integer"),
        ("DIVA_IMAGE_MAX_OUTPUT_BYTES", "-1", "positive integer"),
        ("DIVA_DOCUMENT_MAX_PAGES", "0", "positive integer"),
        ("DIVA_DOCUMENT_MAX_INPUTS", "-1", "positive integer"),
        ("DIVA_DOCUMENT_MAX_OUTPUT_BYTES", "invalid", "positive integer"),
    ],
)
def test_load_settings_rejects_invalid_values(key: str, value: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        load_settings({key: value})


def test_load_settings_requires_telegram_token_only_when_requested() -> None:
    with pytest.raises(ConfigurationError, match="TELEGRAM_BOT_TOKEN"):
        load_settings({}, require_telegram=True)

    settings = load_settings({"TELEGRAM_BOT_TOKEN": "token"}, require_telegram=True)
    assert settings.telegram_bot_token == "token"  # noqa: S105 - inert test fixture


@pytest.mark.parametrize("value", ["0", "not-a-number"])
def test_support_chat_id_must_be_a_nonzero_integer(value: str) -> None:
    with pytest.raises(ConfigurationError, match="DIVA_TELEGRAM_SUPPORT_CHAT_ID"):
        load_settings({"DIVA_TELEGRAM_SUPPORT_CHAT_ID": value})


def test_support_chat_id_accepts_group_ids() -> None:
    settings = load_settings({"DIVA_TELEGRAM_SUPPORT_CHAT_ID": "-100123"})

    assert settings.telegram_support_chat_id == -100123


def test_local_file_root_requires_local_api() -> None:
    with pytest.raises(ConfigurationError, match="requires TELEGRAM_API_BASE_URL"):
        load_settings({"TELEGRAM_LOCAL_FILES_ROOT": "/srv/telegram-files"})
    with pytest.raises(ConfigurationError, match="absolute path"):
        load_settings(
            {
                "TELEGRAM_API_BASE_URL": "http://127.0.0.1:8081",
                "TELEGRAM_LOCAL_FILES_ROOT": "relative/path",
            }
        )


def test_persona_sticker_id_rejects_control_characters() -> None:
    with pytest.raises(ConfigurationError, match="DIVA_PERSONA_STICKER_ID"):
        load_settings({"DIVA_PERSONA_STICKER_ID": "first\nsecond"})


def test_settings_repr_does_not_reveal_token() -> None:
    settings = Settings(
        environment="test",
        data_dir=load_settings({}).data_dir,
        log_level="DEBUG",
        telegram_bot_token="very-secret-token",  # noqa: S106 - inert test fixture
        telegram_api_base_url="http://127.0.0.1:8081",
        telegram_persona_sticker_id="persona-file-id",
        media_proxy_url="http://media-proxy.internal:1080",
        media_youtube_cookies_file=Path("/private/sensitive-youtube-cookie.txt"),
        openai_api_key="openai-secret",
        openrouter_api_key="openrouter-secret",
        openai_proxy_url="http://proxy.internal:1080",
        openrouter_proxy_url="http://openrouter-proxy.internal:1080",
        groq_proxy_url="http://proxy.internal:1080",
        gemini_proxy_url="http://proxy.internal:1080",
        telegram_common_enabled=False,
        telegram_file_intake_enabled=False,
        video_enabled=False,
        audio_enabled=False,
    )

    rendered = repr(settings)

    assert "very-secret-token" not in rendered
    assert "openai-secret" not in rendered
    assert "openrouter-secret" not in rendered
    assert "openrouter-proxy.internal" not in rendered
    assert "proxy.internal" not in rendered
    assert "media-proxy.internal" not in rendered
    assert "127.0.0.1" not in rendered
    assert "persona-file-id" not in rendered
    assert "sensitive-youtube-cookie.txt" not in rendered
    assert "configured" in rendered
    assert "telegram_common_enabled=False" in rendered
    assert "telegram_file_intake_enabled=False" in rendered
    assert "video_enabled=False" in rendered
    assert "audio_enabled=False" in rendered


def test_enabled_transcription_requires_a_provider_key() -> None:
    with pytest.raises(ConfigurationError, match="GROQ_API_KEY or OPENAI_API_KEY"):
        load_settings({"DIVA_TRANSCRIPTION_ENABLED": "true"})
    configured = load_settings({"DIVA_TRANSCRIPTION_ENABLED": "true", "GROQ_API_KEY": "secret"})
    assert configured.groq_transcription_model == "whisper-large-v3-turbo"


def test_enabled_knowledge_requires_a_language_provider() -> None:
    with pytest.raises(ConfigurationError, match="language AI"):
        load_settings({"DIVA_KNOWLEDGE_ENABLED": "true"})

    configured = load_settings(
        {
            "DIVA_KNOWLEDGE_ENABLED": "true",
            "GEMINI_API_KEY": "secret",
        }
    )
    assert configured.knowledge_enabled is True


def test_openrouter_becomes_default_text_model_when_configured() -> None:
    configured = load_settings(
        {
            "DIVA_KNOWLEDGE_ENABLED": "true",
            "DIVA_ADVANCED_DOCUMENT_AI_ENABLED": "true",
            "OPENROUTER_API_KEY": "secret",
        }
    )

    assert configured.knowledge_model == "deepseek/deepseek-v4.1-flash"
    assert configured.advanced_document_model == "deepseek/deepseek-v4.1-flash"


def test_enabled_telemetry_requires_endpoint() -> None:
    with pytest.raises(ConfigurationError, match="OTEL_EXPORTER_OTLP_ENDPOINT"):
        load_settings({"DIVA_OTEL_ENABLED": "true"})


def test_enabled_document_ai_requires_language_provider() -> None:
    with pytest.raises(ConfigurationError, match="language AI"):
        load_settings({"DIVA_ADVANCED_DOCUMENT_AI_ENABLED": "true"})
    configured = load_settings(
        {"DIVA_ADVANCED_DOCUMENT_AI_ENABLED": "true", "GROQ_API_KEY": "secret"}
    )
    assert configured.groq_api_key == "secret"


def test_enabled_image_ai_requires_image_provider() -> None:
    with pytest.raises(ConfigurationError, match="Cloudflare, Replicate or OpenAI"):
        load_settings({"DIVA_ADVANCED_IMAGE_AI_ENABLED": "true"})
    configured = load_settings(
        {"DIVA_ADVANCED_IMAGE_AI_ENABLED": "true", "REPLICATE_API_TOKEN": "secret"}
    )
    assert configured.replicate_api_token == "secret"  # noqa: S105 - inert test fixture


def test_cloudflare_credentials_must_be_configured_together() -> None:
    with pytest.raises(ConfigurationError, match="configured together"):
        load_settings({"CLOUDFLARE_API_TOKEN": "secret"})


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", " TRUE "])
def test_boolean_setting_accepts_true_spellings(value: str) -> None:
    assert load_settings({"DIVA_TELEGRAM_COMMON_ENABLED": value}).telegram_common_enabled


@pytest.mark.parametrize("value", ["0", "false", "no", "off", " FALSE "])
def test_boolean_setting_accepts_false_spellings(value: str) -> None:
    assert not load_settings({"DIVA_TELEGRAM_COMMON_ENABLED": value}).telegram_common_enabled


@given(st.sampled_from(["development", "test", "production"]))
def test_environment_round_trips_for_every_supported_value(environment: str) -> None:
    settings = load_settings({"DIVA_ENVIRONMENT": environment.upper()})

    assert settings.environment == environment
