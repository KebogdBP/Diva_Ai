"""Composition root allowed to connect every application layer."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, Dispatcher

from diva.application.artifact_cleanup import ArtifactCleanupService, ArtifactCleanupWorker
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.session_service import TelegramShellService
from diva.core.capabilities import CapabilityRegistry
from diva.core.time import SystemClock
from diva.infrastructure.config import ConfigurationError, Settings
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.intake.telegram import TelegramContentSource
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.infrastructure.telegram.session import build_telegram_session
from diva.interfaces.telegram.app import TelegramApplication
from diva.interfaces.telegram.common_router import build_common_router
from diva.interfaces.telegram.file_router import build_file_router
from diva.interfaces.telegram.media_router import build_media_router
from diva.interfaces.telegram.presenters import RussianPresenter
from diva.interfaces.telegram.router_registry import RouterRegistry
from diva.modules.audio.manifest import audio_capabilities
from diva.modules.video.manifest import video_capabilities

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
    bot = Bot(
        settings.telegram_bot_token,
        session=build_telegram_session(
            api_base_url=settings.telegram_api_base_url,
            timeout_seconds=settings.telegram_request_timeout_seconds,
        ),
    )
    capabilities = CapabilityRegistry(
        video_capabilities(enabled=settings.video_enabled)
        + audio_capabilities(enabled=settings.audio_enabled)
    )
    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        capabilities,
    )
    presenter = RussianPresenter()
    registry = RouterRegistry()
    registry.register(
        "common",
        build_common_router(shell, presenter),
        enabled=settings.telegram_common_enabled,
    )

    store = FilesystemArtifactStore(settings.data_dir / "artifacts")
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        store,
        MagicMimeDetector(),
        clock,
        uuid4,
    )
    workflow = FileIntakeWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        clock,
        uuid4,
    )
    upload_policy = IntakePolicy(
        max_bytes=settings.telegram_upload_max_bytes,
        minimum_free_bytes=settings.minimum_free_disk_bytes,
        ttl=timedelta(hours=1),
        allowed_mime_types=frozenset(
            {
                "application/octet-stream",
                "application/ogg",
                "application/pdf",
                "application/zip",
                "audio/flac",
                "audio/mpeg",
                "audio/wav",
                "image/gif",
                "image/jpeg",
                "image/png",
                "image/webp",
                "text/plain",
                "video/mp4",
                "video/x-matroska",
                "video/x-msvideo",
            }
        ),
    )
    registry.register(
        "file_intake",
        build_file_router(
            workflow,
            upload_policy,
            bot,
            presenter,
            lambda bot, file_id, filename, mime_type: TelegramContentSource(
                bot,
                file_id=file_id,
                filename=filename,
                declared_mime_type=mime_type,
            ),
        ),
        enabled=settings.telegram_file_intake_enabled,
    )
    registry.register(
        "video",
        build_media_router("video", shell, presenter),
        enabled=settings.video_enabled,
    )
    registry.register(
        "audio",
        build_media_router("audio", shell, presenter),
        enabled=settings.audio_enabled,
    )

    dispatcher = Dispatcher()
    registry.include_in(dispatcher)
    cleanup = ArtifactCleanupService(
        lambda: SQLiteUnitOfWork(factory),
        store,
        clock,
    )
    cleanup_worker = ArtifactCleanupWorker(
        cleanup,
        interval_seconds=300,
        batch_size=100,
    )
    return TelegramApplication(bot, dispatcher, (cleanup_worker,))
