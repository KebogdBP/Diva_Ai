"""Typed startup configuration loaded once by the composition root."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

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
    telegram_common_enabled: bool = True

    def __repr__(self) -> str:
        token_state = "configured" if self.telegram_bot_token else "not configured"
        return (
            "Settings("
            f"environment={self.environment!r}, "
            f"data_dir={self.data_dir!r}, "
            f"log_level={self.log_level!r}, "
            f"telegram_bot_token=<{token_state}>, "
            f"telegram_common_enabled={self.telegram_common_enabled!r}"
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
    raw_token = source.get("TELEGRAM_BOT_TOKEN", "").strip()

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
    if require_telegram and not raw_token:
        raise ConfigurationError("TELEGRAM_BOT_TOKEN is required for Telegram startup")

    return Settings(
        environment=cast(Environment, raw_environment),
        data_dir=Path(raw_data_dir),
        log_level=cast(LogLevel, raw_log_level),
        telegram_bot_token=raw_token or None,
        telegram_common_enabled=_parse_boolean(
            source,
            "DIVA_TELEGRAM_COMMON_ENABLED",
            default=True,
        ),
    )
