from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.infrastructure.config import ConfigurationError, Settings, load_settings


def test_load_settings_uses_safe_defaults() -> None:
    settings = load_settings({})

    assert settings.environment == "development"
    assert settings.data_dir.as_posix() == "var"
    assert settings.log_level == "INFO"
    assert settings.telegram_bot_token is None


def test_load_settings_normalizes_values() -> None:
    settings = load_settings(
        {
            "DIVA_ENVIRONMENT": " Production ",
            "DIVA_DATA_DIR": "/srv/apps/diva-ai/var",
            "DIVA_LOG_LEVEL": "warning",
            "TELEGRAM_BOT_TOKEN": " secret-value ",
        }
    )

    assert settings.environment == "production"
    assert settings.data_dir.as_posix() == "/srv/apps/diva-ai/var"
    assert settings.log_level == "WARNING"
    assert settings.telegram_bot_token == "secret-value"  # noqa: S105 - inert test fixture


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("DIVA_ENVIRONMENT", "staging", "DIVA_ENVIRONMENT"),
        ("DIVA_LOG_LEVEL", "TRACE", "DIVA_LOG_LEVEL"),
        ("DIVA_DATA_DIR", "  ", "DIVA_DATA_DIR"),
        ("DIVA_DATA_DIR", "bad\x00path", "null byte"),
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


def test_settings_repr_does_not_reveal_token() -> None:
    settings = Settings(
        environment="test",
        data_dir=load_settings({}).data_dir,
        log_level="DEBUG",
        telegram_bot_token="very-secret-token",  # noqa: S106 - inert test fixture
    )

    rendered = repr(settings)

    assert "very-secret-token" not in rendered
    assert "configured" in rendered


@given(st.sampled_from(["development", "test", "production"]))
def test_environment_round_trips_for_every_supported_value(environment: str) -> None:
    settings = load_settings({"DIVA_ENVIRONMENT": environment.upper()})

    assert settings.environment == environment
