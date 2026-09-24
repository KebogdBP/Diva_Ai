"""Composition root allowed to connect every application layer."""

from __future__ import annotations

import os
import socket
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, Dispatcher

from diva.application.artifact_cleanup import ArtifactCleanupService, ArtifactCleanupWorker
from diva.application.delivery_ledger import DeliveryLedgerService, LedgeredArtifactDelivery
from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_media import (
    DurableMediaService,
    QueuedMediaActions,
    QueuedMediaDownloads,
)
from diva.application.durable_worker import DurableJobController, DurableJobWorker
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.media_actions import (
    MediaAction,
    MediaActionHandler,
    MediaDownloadHandler,
)
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import ContentSource
from diva.application.ports.media import ProgressCallback
from diva.application.session_service import TelegramShellService
from diva.core.artifacts import Artifact
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import ValidationError
from diva.core.media import MediaFormat, TimeRange
from diva.core.time import SystemClock
from diva.infrastructure.config import ConfigurationError, Settings
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.delivery.disabled_links import DisabledTemporaryLinkProvider
from diva.infrastructure.delivery.telegram import TelegramArtifactDelivery
from diva.infrastructure.intake.telegram import TelegramContentSource
from diva.infrastructure.media.ffmpeg import FFmpegAdapter, FFprobeAdapter
from diva.infrastructure.media.ytdlp import YtDlpAdapter
from diva.infrastructure.processes import AsyncioProcessRunner
from diva.infrastructure.resource_limiter import InProcessResourceLimiter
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
from diva.modules.audio.service import (
    AudioConvertCommand,
    AudioDownloadCommand,
    AudioExtractCommand,
    AudioService,
    AudioTrimCommand,
)
from diva.modules.video.manifest import video_capabilities
from diva.modules.video.service import (
    VideoConvertCommand,
    VideoDownloadCommand,
    VideoGifCommand,
    VideoService,
    VideoTrimCommand,
)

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
    durable_jobs = DurableJobService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        uuid4,
    )
    job_controller = DurableJobController(durable_jobs)
    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        capabilities,
        job_controller,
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
    process_runner = AsyncioProcessRunner()
    probe = FFprobeAdapter(store, process_runner)
    processor = FFmpegAdapter(store, process_runner)
    downloader = YtDlpAdapter(process_runner)
    video_service = VideoService(probe, processor, downloader)
    audio_service = AudioService(probe, processor, downloader)
    telegram_delivery = TelegramArtifactDelivery(
        bot,
        store,
        DisabledTemporaryLinkProvider(),
        max_upload_bytes=settings.http_download_max_bytes,
    )
    delivery = LedgeredArtifactDelivery(
        DeliveryLedgerService(
            lambda: SQLiteUnitOfWork(factory),
            clock,
            uuid4,
        ),
        telegram_delivery,
    )
    media_workflow = MediaWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        delivery,
        InProcessResourceLimiter(
            {
                ResourceClass.CPU_MEDIA: 1,
                ResourceClass.NETWORK: 2,
            }
        ),
        capabilities,
        clock,
        uuid4,
    )
    media_policy = IntakePolicy(
        max_bytes=settings.http_download_max_bytes,
        minimum_free_bytes=settings.minimum_free_disk_bytes,
        ttl=timedelta(hours=1),
        allowed_mime_types=frozenset(
            {
                "audio/flac",
                "audio/mp4",
                "audio/mpeg",
                "audio/ogg",
                "audio/wav",
                "image/gif",
                "video/mp4",
                "video/webm",
                "video/x-matroska",
            }
        ),
    )
    action_handlers: dict[MediaAction, MediaActionHandler] = {}
    download_handlers: dict[str, MediaDownloadHandler] = {}

    if settings.video_enabled:

        async def video_convert(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await video_service.convert(
                VideoConvertCommand(artifact, MediaFormat.MP4),
                progress=progress,
            )

        async def video_trim(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            info = await video_service.inspect(artifact)
            duration_ms = min(info.duration_ms, 10_000)
            if duration_ms <= 0:
                raise ValidationError("video duration is unavailable")
            return await video_service.trim(
                VideoTrimCommand(artifact, TimeRange(0, duration_ms)),
                progress=progress,
            )

        async def video_gif(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            info = await video_service.inspect(artifact)
            duration_ms = min(info.duration_ms, 5_000)
            if duration_ms <= 0:
                raise ValidationError("video duration is unavailable")
            return await video_service.gif(
                VideoGifCommand(artifact, TimeRange(0, duration_ms)),
                progress=progress,
            )

        action_handlers.update(
            {
                MediaAction.VIDEO_CONVERT: video_convert,
                MediaAction.VIDEO_TRIM: video_trim,
                MediaAction.VIDEO_GIF: video_gif,
            }
        )

        async def video_download(url: str, progress: ProgressCallback) -> ContentSource:
            return video_service.download(
                VideoDownloadCommand(url, settings.http_download_max_bytes),
                progress=progress,
            )

        download_handlers["video"] = video_download

    if settings.audio_enabled:

        async def audio_extract(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await audio_service.extract_from_video(
                AudioExtractCommand(artifact),
                progress=progress,
            )

        async def audio_convert(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await audio_service.convert(
                AudioConvertCommand(artifact, MediaFormat.MP3),
                progress=progress,
            )

        async def audio_compress(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await audio_service.compress(
                AudioConvertCommand(artifact, MediaFormat.MP3, 128),
                progress=progress,
            )

        async def audio_trim(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            info = await audio_service.inspect(artifact)
            duration_ms = min(info.duration_ms, 30_000)
            if duration_ms <= 0:
                raise ValidationError("audio duration is unavailable")
            return await audio_service.trim(
                AudioTrimCommand(artifact, TimeRange(0, duration_ms)),
                progress=progress,
            )

        action_handlers.update(
            {
                MediaAction.AUDIO_EXTRACT: audio_extract,
                MediaAction.AUDIO_CONVERT: audio_convert,
                MediaAction.AUDIO_COMPRESS: audio_compress,
                MediaAction.AUDIO_TRIM: audio_trim,
            }
        )

        async def audio_download(url: str, progress: ProgressCallback) -> ContentSource:
            return audio_service.download(
                AudioDownloadCommand(url, settings.http_download_max_bytes),
                progress=progress,
            )

        download_handlers["audio"] = audio_download

    durable_media = DurableMediaService(
        lambda: SQLiteUnitOfWork(factory),
        durable_jobs,
        media_workflow,
        action_handlers,
        download_handlers,
        capabilities,
        media_policy,
        clock,
        uuid4,
    )
    media_actions = QueuedMediaActions(durable_media)
    media_downloads = QueuedMediaDownloads(durable_media)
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
            media_actions,
        ),
        enabled=settings.telegram_file_intake_enabled,
    )
    registry.register(
        "video",
        build_media_router("video", shell, media_actions, media_downloads, presenter),
        enabled=settings.video_enabled,
    )
    registry.register(
        "audio",
        build_media_router("audio", shell, media_actions, media_downloads, presenter),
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
    claim_policy = ClaimPolicy(
        lease_for=timedelta(seconds=60),
        per_user_limit=1,
        resource_limits={
            ResourceClass.CPU_MEDIA: 1,
            ResourceClass.NETWORK: 2,
        },
    )
    worker_prefix = f"{socket.gethostname()}:{os.getpid()}"
    media_workers = (
        DurableJobWorker(
            durable_jobs,
            {"media": durable_media.handle},
            queue="media_cpu",
            worker_id=f"{worker_prefix}:media",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
        ),
        DurableJobWorker(
            durable_jobs,
            {"media": durable_media.handle},
            queue="network",
            worker_id=f"{worker_prefix}:network:1",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
        ),
        DurableJobWorker(
            durable_jobs,
            {"media": durable_media.handle},
            queue="network",
            worker_id=f"{worker_prefix}:network:2",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
        ),
    )
    return TelegramApplication(bot, dispatcher, (cleanup_worker, *media_workers))
