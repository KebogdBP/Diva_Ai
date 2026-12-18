from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from diva.bootstrap import (
    _direct_chat_routes,
    _language_model_routes,
    build_telegram_application,
)
from diva.infrastructure.config import ConfigurationError, Settings

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"


def settings(
    tmp_path: Path,
    *,
    token: str | None = "123456:TEST_TOKEN",  # noqa: S107 - inert fixture
) -> Settings:
    return Settings("test", tmp_path / "var", "INFO", token)


def test_openrouter_deepseek_is_the_primary_language_route(tmp_path: Path) -> None:
    configured = Settings(
        environment="test",
        data_dir=tmp_path / "var",
        log_level="INFO",
        telegram_bot_token=None,
        openrouter_api_key="openrouter-test-key",
        gemini_api_key="gemini-test-key",
        groq_api_key="groq-test-key",
        cloudflare_api_token="cloudflare-test-token",  # noqa: S106 - inert fixture
        cloudflare_account_id="cloudflare-account",
    )

    routes = _language_model_routes(configured, frozenset({"document.understand"}))

    assert [route.id for route in routes[:4]] == [
        "openrouter-deepseek-v1",
        "groq-v1",
        "cloudflare-v1",
        "gemini-v1",
    ]
    assert routes[0].provider.provider_id == "openrouter-deepseek"


def test_direct_chat_prefers_free_routes_before_deepseek(tmp_path: Path) -> None:
    configured = Settings(
        environment="test",
        data_dir=tmp_path / "var",
        log_level="INFO",
        telegram_bot_token=None,
        openrouter_api_key="openrouter-test-key",
        gemini_api_key="gemini-test-key",
        groq_api_key="groq-test-key",
        cloudflare_api_token="cloudflare-test-token",  # noqa: S106 - inert fixture
        cloudflare_account_id="cloudflare-account",
    )

    routes = _direct_chat_routes(configured)

    assert [route.provider.provider_id for route in routes] == [
        "groq",
        "cloudflare-workers-ai",
        "gemini",
        "openrouter-deepseek",
    ]


def test_composition_root_enables_direct_chat_when_chat_key_exists(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        groq_api_key="groq-test-key",
    )

    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    assert "direct_chat" in [router.name for router in application.dispatcher.sub_routers]
    asyncio.run(application.bot.session.close())


def test_composition_root_migrates_database_and_builds_enabled_router(tmp_path: Path) -> None:
    application = build_telegram_application(settings(tmp_path), migrations_dir=MIGRATIONS_DIR)

    assert (tmp_path / "var" / "diva.sqlite3").is_file()
    assert [router.name for router in application.dispatcher.sub_routers] == [
        "audio",
        "common",
        "document",
        "file_intake",
        "image",
        "video",
        "friendly_input",
    ]
    assert len(application.background_services) == 5
    asyncio.run(application.bot.session.close())


def test_composition_root_supports_feature_flag(tmp_path: Path) -> None:
    disabled = Settings(
        environment="test",
        data_dir=tmp_path / "var",
        log_level="INFO",
        telegram_bot_token="123456:TEST_TOKEN",  # noqa: S106 - inert fixture
        telegram_common_enabled=False,
        telegram_file_intake_enabled=False,
        video_enabled=False,
        audio_enabled=False,
        image_enabled=False,
        document_enabled=False,
    )
    application = build_telegram_application(disabled, migrations_dir=MIGRATIONS_DIR)

    assert application.dispatcher.sub_routers == []
    asyncio.run(application.bot.session.close())


def test_composition_root_configures_local_telegram_api(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        telegram_api_base_url="http://127.0.0.1:8081",
        telegram_request_timeout_seconds=90,
    )
    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    assert application.bot.session.api.is_local
    assert application.bot.session.api.base.startswith("http://127.0.0.1:8081")
    assert application.bot.session.timeout == 90
    asyncio.run(application.bot.session.close())


def test_composition_root_requires_token_before_creating_data(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="TELEGRAM_BOT_TOKEN"):
        build_telegram_application(settings(tmp_path, token=None), migrations_dir=MIGRATIONS_DIR)

    assert not (tmp_path / "var").exists()


def test_composition_root_builds_transcription_worker_and_router(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        openai_api_key="openai-test-key",
        transcription_enabled=True,
    )
    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    assert "transcription" in [router.name for router in application.dispatcher.sub_routers]
    assert len(application.background_services) == 6
    asyncio.run(application.bot.session.close())


def test_composition_root_builds_shared_ai_worker_and_knowledge_router(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        openai_api_key="openai-test-key",
        transcription_enabled=True,
        knowledge_enabled=True,
    )
    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    router_names = [router.name for router in application.dispatcher.sub_routers]
    assert "transcription" in router_names
    assert "knowledge" in router_names
    assert len(application.background_services) == 6
    asyncio.run(application.bot.session.close())


def test_composition_root_builds_advanced_router_and_shared_worker(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        openai_api_key="openai-test-key",
        ocr_enabled=True,
        advanced_document_ai_enabled=True,
        advanced_image_ai_enabled=True,
    )
    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    assert "advanced" in [router.name for router in application.dispatcher.sub_routers]
    assert len(application.background_services) == 6
    asyncio.run(application.bot.session.close())


def test_composition_root_can_enable_billing_router_without_provider_key(tmp_path: Path) -> None:
    configured = settings(tmp_path)
    configured = Settings(
        environment=configured.environment,
        data_dir=configured.data_dir,
        log_level=configured.log_level,
        telegram_bot_token=configured.telegram_bot_token,
        billing_enabled=True,
    )
    application = build_telegram_application(configured, migrations_dir=MIGRATIONS_DIR)

    assert "billing" in [router.name for router in application.dispatcher.sub_routers]
    asyncio.run(application.bot.session.close())
