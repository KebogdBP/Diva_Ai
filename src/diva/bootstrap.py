"""Composition root allowed to connect every application layer."""

from __future__ import annotations

from pathlib import Path

from aiogram import Bot, Dispatcher

from diva.application.session_service import TelegramShellService
from diva.core.capabilities import CapabilityRegistry
from diva.core.time import SystemClock
from diva.infrastructure.config import ConfigurationError, Settings
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.interfaces.telegram.app import TelegramApplication
from diva.interfaces.telegram.common_router import build_common_router
from diva.interfaces.telegram.presenters import RussianPresenter
from diva.interfaces.telegram.router_registry import RouterRegistry

_PACKAGED_MIGRATIONS_DIR = Path(__file__).with_name("migrations")
_SOURCE_MIGRATIONS_DIR = Path(__file__).parents[2] / "migrations" / "versions"
DEFAULT_MIGRATIONS_DIR = (
    _PACKAGED_MIGRATIONS_DIR if _PACKAGED_MIGRATIONS_DIR.is_dir() else _SOURCE_MIGRATIONS_DIR
)


def build_telegram_application(
    settings: Settings,
    *,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> TelegramApplication:
    """Build a ready-to-run app without making Telegram network requests."""
    if settings.telegram_bot_token is None:
        raise ConfigurationError("TELEGRAM_BOT_TOKEN is required for Telegram startup")

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    database_path = settings.data_dir / "diva.sqlite3"
    clock = SystemClock()
    connection = open_connection(database_path)
    try:
        migrate(connection, migrations_dir, applied_at=clock.now())
    finally:
        connection.close()

    factory = connection_factory(database_path)
    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        CapabilityRegistry(),
    )
    presenter = RussianPresenter()
    registry = RouterRegistry()
    registry.register(
        "common",
        build_common_router(shell, presenter),
        enabled=settings.telegram_common_enabled,
    )

    dispatcher = Dispatcher()
    registry.include_in(dispatcher)
    bot = Bot(settings.telegram_bot_token)
    return TelegramApplication(bot, dispatcher)
