"""Composition root allowed to connect every application layer."""

from __future__ import annotations

import os
import socket
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, Dispatcher

from diva.application.artifact_cleanup import ArtifactCleanupService, ArtifactCleanupWorker
from diva.application.billing import BillingService
from diva.application.delivery_ledger import DeliveryLedgerService, LedgeredArtifactDelivery
from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_media import (
    DurableMediaService,
    QueuedMediaActions,
    QueuedMediaDownloads,
)
from diva.application.durable_worker import (
    DurableJobController,
    DurableJobHandler,
    DurableJobWorker,
)
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.media_actions import (
    MediaAction,
    MediaActionHandler,
    MediaDownloadHandler,
    MultiMediaActionHandler,
    TrimMediaActionHandler,
)
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import ContentSource
from diva.application.ports.media import ProgressCallback
from diva.application.session_service import TelegramShellService
from diva.application.usage import OperationUsageService
from diva.core.artifacts import Artifact
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.documents import PageSelection
from diva.core.errors import ValidationError
from diva.core.images import CropBox, ImageFormat
from diva.core.media import MediaFormat, TimeRange
from diva.core.time import SystemClock
from diva.infrastructure.config import ConfigurationError, Settings
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.delivery.disabled_links import DisabledTemporaryLinkProvider
from diva.infrastructure.delivery.telegram import (
    TelegramArtifactDelivery,
    TelegramTextResultDelivery,
)
from diva.infrastructure.documents.local import LocalDocumentProcessor
from diva.infrastructure.images.pillow import PillowImageProcessor
from diva.infrastructure.intake.telegram import TelegramContentSource
from diva.infrastructure.intelligence.audio import FFmpegAudioPreparer
from diva.infrastructure.intelligence.cloudflare_images import CloudflareImageProvider
from diva.infrastructure.intelligence.local_ocr import LocalOCRProvider
from diva.infrastructure.intelligence.openai import OpenAITranscriptionProvider
from diva.infrastructure.intelligence.openai_chat import (
    OpenAICompatibleChatModel,
    OpenAICompatibleStructuredLanguageModel,
)
from diva.infrastructure.intelligence.openai_images import OpenAIImageProvider
from diva.infrastructure.intelligence.openai_responses import OpenAIStructuredLanguageModel
from diva.infrastructure.intelligence.platform_content import YtDlpPlatformContentProvider
from diva.infrastructure.intelligence.replicate import ReplicateImageProvider
from diva.infrastructure.intelligence.subtitles import FFmpegSubtitleSource
from diva.infrastructure.media.ffmpeg import FFmpegAdapter, FFprobeAdapter
from diva.infrastructure.media.ytdlp import YtDlpAdapter
from diva.infrastructure.observability import build_job_telemetry
from diva.infrastructure.payments.telegram import TelegramStarsInvoiceSender
from diva.infrastructure.processes import AsyncioProcessRunner
from diva.infrastructure.resource_limiter import InProcessResourceLimiter
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.infrastructure.telegram.session import build_telegram_session
from diva.intelligence.chat import DirectChatService
from diva.intelligence.comment_translation import CommentTranslationService
from diva.intelligence.document_ai import DocumentIntelligenceService
from diva.intelligence.durable import DurableTranscriptionService, QueuedTranscriptions
from diva.intelligence.durable_advanced import DurableAdvancedService, QueuedAdvanced
from diva.intelligence.durable_knowledge import DurableKnowledgeService, QueuedKnowledge
from diva.intelligence.durable_text_export import DurableTextExportService, TextExportGateway
from diva.intelligence.durable_url import DurableUrlContentService, QueuedUrlContent
from diva.intelligence.exports import TranscriptExporter
from diva.intelligence.image_ai import (
    ImageAIService,
    ImageAITask,
    ImageProviderRoute,
    VersionedImageAIRouter,
)
from diva.intelligence.knowledge import KnowledgeService
from diva.intelligence.language import ModelBudget
from diva.intelligence.routing import (
    ChatModelRoute,
    LanguageModelRoute,
    VersionedChatModelRouter,
    VersionedLanguageModelRouter,
)
from diva.intelligence.text_exports import TextDocumentExporter
from diva.intelligence.transcription import TranscriptionService
from diva.interfaces.telegram.advanced_router import build_advanced_router
from diva.interfaces.telegram.app import BackgroundService, TelegramApplication
from diva.interfaces.telegram.billing_router import build_billing_router
from diva.interfaces.telegram.common_router import build_common_router
from diva.interfaces.telegram.conversation_sessions import AIConversationSessions
from diva.interfaces.telegram.direct_chat_router import build_direct_chat_router
from diva.interfaces.telegram.file_router import build_file_router
from diva.interfaces.telegram.input_router import UrlTrimSessions, build_input_router
from diva.interfaces.telegram.job_notifier import TelegramJobFailureNotifier
from diva.interfaces.telegram.knowledge_router import build_knowledge_router
from diva.interfaces.telegram.media_router import (
    MediaCoverSessions,
    MediaTrimSessions,
    build_media_router,
)
from diva.interfaces.telegram.middleware import TelegramFloodProtectionMiddleware
from diva.interfaces.telegram.presenters import RussianPresenter
from diva.interfaces.telegram.progress_notifier import TelegramMediaProgressNotifier
from diva.interfaces.telegram.router_registry import RouterRegistry
from diva.interfaces.telegram.support_reply_router import build_support_reply_router
from diva.interfaces.telegram.transcription_router import (
    TelegramTranscriptReadyNotifier,
    TelegramUrlContentReadyNotifier,
    build_transcription_router,
)
from diva.modules.advanced.manifest import advanced_capabilities
from diva.modules.audio.manifest import audio_capabilities
from diva.modules.audio.service import (
    AudioConvertCommand,
    AudioCoverCommand,
    AudioDownloadCommand,
    AudioExtractCommand,
    AudioService,
    AudioTrimCommand,
)
from diva.modules.documents.manifest import document_capabilities
from diva.modules.documents.service import DocumentService
from diva.modules.images.manifest import image_capabilities
from diva.modules.images.service import (
    ImageCompressCommand,
    ImageConvertCommand,
    ImageCropCommand,
    ImageResizeCommand,
    ImageRotateCommand,
    ImageService,
)
from diva.modules.knowledge.manifest import knowledge_capabilities
from diva.modules.source.manifest import source_capabilities
from diva.modules.text.manifest import text_capabilities
from diva.modules.transcript.manifest import transcript_capabilities
from diva.modules.video.manifest import video_capabilities
from diva.modules.video.service import (
    VideoConvertCommand,
    VideoCoverCommand,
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
            local_files_root=settings.telegram_local_files_root,
        ),
    )
    failure_notifier = TelegramJobFailureNotifier(
        bot,
        support_chat_id=settings.telegram_support_chat_id,
    )
    capabilities = CapabilityRegistry(
        video_capabilities(enabled=settings.video_enabled)
        + audio_capabilities(enabled=settings.audio_enabled)
        + transcript_capabilities(enabled=settings.transcription_enabled)
        + source_capabilities(
            transcription_enabled=settings.transcription_enabled,
            comments_enabled=settings.video_enabled,
            comments_translation_enabled=settings.advanced_document_ai_enabled,
        )
        + text_capabilities(enabled=True)
        + knowledge_capabilities(enabled=settings.knowledge_enabled)
        + image_capabilities(enabled=settings.image_enabled)
        + document_capabilities(enabled=settings.document_enabled)
        + advanced_capabilities(
            ocr_enabled=settings.ocr_enabled,
            document_ai_enabled=settings.advanced_document_ai_enabled,
            image_ai_enabled=settings.advanced_image_ai_enabled,
        )
    )
    billing = BillingService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        uuid4,
    )
    usage = OperationUsageService(lambda: SQLiteUnitOfWork(factory))
    durable_jobs = DurableJobService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        uuid4,
        billing_lifecycle=billing,
        max_unfinished_per_user=settings.durable_max_unfinished_per_user,
    )
    job_telemetry = build_job_telemetry(
        enabled=settings.otel_enabled,
        endpoint=settings.otel_endpoint,
        service_name=settings.otel_service_name,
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
    if settings.telegram_support_chat_id is not None:
        registry.register(
            "support_reply",
            build_support_reply_router(settings.telegram_support_chat_id),
            enabled=True,
        )
    direct_chat_routes = _direct_chat_routes(settings)
    direct_chat_enabled = bool(direct_chat_routes)
    registry.register(
        "common",
        build_common_router(
            shell,
            presenter,
            chat_enabled=direct_chat_enabled,
        ),
        enabled=settings.telegram_common_enabled,
    )
    registry.register(
        "billing",
        build_billing_router(billing, TelegramStarsInvoiceSender(bot), presenter),
        enabled=settings.billing_enabled,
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
                "audio/mp4",
                "audio/mpeg",
                "audio/ogg",
                "audio/wav",
                "image/gif",
                "image/jpeg",
                "image/png",
                "image/webp",
                "text/plain",
                "video/mp4",
                "video/quicktime",
                "video/webm",
                "video/x-matroska",
                "video/x-msvideo",
            }
        ),
    )
    process_runner = AsyncioProcessRunner()
    probe = FFprobeAdapter(store, process_runner)
    processor = FFmpegAdapter(store, process_runner)
    image_service = ImageService(
        PillowImageProcessor(
            store,
            max_pixels=settings.image_max_pixels,
            max_output_bytes=settings.image_max_output_bytes,
        ),
        max_pixels=settings.image_max_pixels,
    )
    document_service = DocumentService(
        LocalDocumentProcessor(
            store,
            process_runner,
            max_pages=settings.document_max_pages,
            max_inputs=settings.document_max_inputs,
            max_output_bytes=settings.document_max_output_bytes,
        ),
        max_pages=settings.document_max_pages,
        max_inputs=settings.document_max_inputs,
    )
    downloader = YtDlpAdapter(
        process_runner,
        proxy_url=settings.media_proxy_url,
        youtube_cookies_file=settings.media_youtube_cookies_file,
        external_downloader="aria2c" if settings.media_use_aria2c else None,
    )
    video_service = VideoService(probe, processor, downloader, processor)
    audio_service = AudioService(probe, processor, downloader, processor)
    telegram_delivery = TelegramArtifactDelivery(
        bot,
        store,
        DisabledTemporaryLinkProvider(),
        max_upload_bytes=settings.http_download_max_bytes,
        media_probe=probe,
    )
    telegram_text_delivery = TelegramTextResultDelivery(bot, store)
    delivery_ledger = DeliveryLedgerService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        uuid4,
    )
    delivery = LedgeredArtifactDelivery(
        delivery_ledger,
        telegram_delivery,
    )
    text_delivery = LedgeredArtifactDelivery(delivery_ledger, telegram_text_delivery)
    media_workflow = MediaWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        delivery,
        InProcessResourceLimiter(
            {
                ResourceClass.CPU_MEDIA: 1,
                ResourceClass.CPU_DOCUMENTS: 1,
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
                "application/pdf",
                "application/zip",
                "audio/flac",
                "audio/mp4",
                "audio/mpeg",
                "audio/ogg",
                "audio/wav",
                "image/gif",
                "image/jpeg",
                "image/png",
                "image/webp",
                "text/plain",
                "video/mp4",
                "video/quicktime",
                "video/webm",
                "video/x-matroska",
            }
        ),
    )
    action_handlers: dict[MediaAction, MediaActionHandler] = {}
    trim_action_handlers: dict[MediaAction, TrimMediaActionHandler] = {}
    multi_action_handlers: dict[MediaAction, MultiMediaActionHandler] = {}
    download_handlers: dict[str, MediaDownloadHandler] = {}

    if settings.video_enabled:

        async def video_convert(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await video_service.convert(
                VideoConvertCommand(artifact, MediaFormat.MP4),
                progress=progress,
            )

        def video_format_handler(target: MediaFormat) -> MediaActionHandler:
            async def handler(
                artifact: Artifact,
                progress: ProgressCallback,
            ) -> ContentSource:
                return await video_service.convert(
                    VideoConvertCommand(artifact, target),
                    progress=progress,
                )

            return handler

        async def video_cover(
            artifacts: tuple[Artifact, ...],
            progress: ProgressCallback,
        ) -> ContentSource:
            if len(artifacts) != 2:
                raise ValidationError("video cover requires a video and an image")
            return await video_service.add_cover(
                VideoCoverCommand(artifacts[0], artifacts[1]),
                progress=progress,
            )

        async def video_trim(
            artifact: Artifact,
            time_range: TimeRange,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await video_service.trim(
                VideoTrimCommand(artifact, time_range),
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
                MediaAction.VIDEO_TO_MP4: video_format_handler(MediaFormat.MP4),
                MediaAction.VIDEO_TO_WEBM: video_format_handler(MediaFormat.WEBM),
                MediaAction.VIDEO_TO_MOV: video_format_handler(MediaFormat.MOV),
                MediaAction.VIDEO_TO_MKV: video_format_handler(MediaFormat.MKV),
                MediaAction.VIDEO_GIF: video_gif,
            }
        )
        multi_action_handlers[MediaAction.VIDEO_COVER] = video_cover
        trim_action_handlers[MediaAction.VIDEO_TRIM] = video_trim

        async def video_download(
            url: str,
            video_height: int | None,
            audio_bitrate_kbps: int | None,
            time_range: TimeRange | None,
            progress: ProgressCallback,
        ) -> ContentSource:
            if video_height is None or audio_bitrate_kbps is not None:
                raise ValidationError("video download quality is invalid")
            return video_service.download(
                VideoDownloadCommand(
                    url,
                    settings.http_download_max_bytes,
                    height=video_height,
                    time_range=time_range,
                ),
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

        def audio_format_handler(target: MediaFormat) -> MediaActionHandler:
            async def handler(
                artifact: Artifact,
                progress: ProgressCallback,
            ) -> ContentSource:
                return await audio_service.convert(
                    AudioConvertCommand(artifact, target),
                    progress=progress,
                )

            return handler

        async def audio_cover(
            artifacts: tuple[Artifact, ...],
            progress: ProgressCallback,
        ) -> ContentSource:
            if len(artifacts) != 2:
                raise ValidationError("audio cover requires audio and an image")
            return await audio_service.add_cover(
                AudioCoverCommand(artifacts[0], artifacts[1]),
                progress=progress,
            )

        async def audio_compress(artifact: Artifact, progress: ProgressCallback) -> ContentSource:
            return await audio_service.compress(
                AudioConvertCommand(artifact, MediaFormat.MP3, 128),
                progress=progress,
            )

        async def audio_trim(
            artifact: Artifact,
            time_range: TimeRange,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await audio_service.trim(
                AudioTrimCommand(artifact, time_range),
                progress=progress,
            )

        action_handlers.update(
            {
                MediaAction.AUDIO_EXTRACT: audio_extract,
                MediaAction.AUDIO_CONVERT: audio_convert,
                MediaAction.AUDIO_TO_MP3: audio_format_handler(MediaFormat.MP3),
                MediaAction.AUDIO_TO_WAV: audio_format_handler(MediaFormat.WAV),
                MediaAction.AUDIO_TO_M4A: audio_format_handler(MediaFormat.M4A),
                MediaAction.AUDIO_TO_FLAC: audio_format_handler(MediaFormat.FLAC),
                MediaAction.AUDIO_TO_OGG: audio_format_handler(MediaFormat.OGG),
                MediaAction.AUDIO_TO_OPUS: audio_format_handler(MediaFormat.OPUS),
                MediaAction.AUDIO_COMPRESS: audio_compress,
            }
        )
        multi_action_handlers[MediaAction.AUDIO_COVER] = audio_cover
        trim_action_handlers[MediaAction.AUDIO_TRIM] = audio_trim

        async def audio_download(
            url: str,
            video_height: int | None,
            audio_bitrate_kbps: int | None,
            time_range: TimeRange | None,
            progress: ProgressCallback,
        ) -> ContentSource:
            if audio_bitrate_kbps is None or video_height is not None:
                raise ValidationError("audio download quality is invalid")
            return audio_service.download(
                AudioDownloadCommand(
                    url,
                    settings.http_download_max_bytes,
                    bitrate_kbps=audio_bitrate_kbps,
                    time_range=time_range,
                ),
                progress=progress,
            )

        download_handlers["audio"] = audio_download

        async def audio_playlist_download(
            url: str,
            video_height: int | None,
            audio_bitrate_kbps: int | None,
            time_range: TimeRange | None,
            progress: ProgressCallback,
        ) -> ContentSource:
            if audio_bitrate_kbps is None or video_height is not None or time_range is not None:
                raise ValidationError("audio playlist download options are invalid")
            return audio_service.download(
                AudioDownloadCommand(
                    url,
                    settings.http_download_max_bytes,
                    max_items=10,
                    bitrate_kbps=audio_bitrate_kbps,
                ),
                progress=progress,
            )

        download_handlers["audio_playlist"] = audio_playlist_download

    if settings.image_enabled:

        async def image_inspect(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.inspect_report(artifact)

        async def image_resize(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.resize(ImageResizeCommand(artifact, 1280, 1280))

        async def image_compress(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.compress(ImageCompressCommand(artifact, 75))

        async def image_convert(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.convert(ImageConvertCommand(artifact, ImageFormat.WEBP, 85))

        async def image_crop(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            info = await image_service.inspect(artifact)
            side = min(info.width, info.height)
            left = (info.width - side) // 2
            top = (info.height - side) // 2
            return await image_service.crop(
                ImageCropCommand(artifact, CropBox(left, top, left + side, top + side))
            )

        async def image_rotate(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.rotate(ImageRotateCommand(artifact, 90))

        async def image_strip_metadata(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await image_service.strip_metadata(artifact)

        action_handlers.update(
            {
                MediaAction.IMAGE_INSPECT: image_inspect,
                MediaAction.IMAGE_RESIZE: image_resize,
                MediaAction.IMAGE_COMPRESS: image_compress,
                MediaAction.IMAGE_CONVERT: image_convert,
                MediaAction.IMAGE_CROP: image_crop,
                MediaAction.IMAGE_ROTATE: image_rotate,
                MediaAction.IMAGE_STRIP_METADATA: image_strip_metadata,
            }
        )

    if settings.document_enabled:

        async def document_inspect(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.inspect_report(artifact)

        async def pdf_split(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.split_pdf(artifact)

        async def pdf_extract_first(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.extract_pages(artifact, PageSelection((1,)))

        async def pdf_remove_last(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            info = await document_service.inspect(artifact)
            if info.page_count is None:
                raise ValidationError("PDF page count is unavailable")
            return await document_service.remove_pages(
                artifact,
                PageSelection((info.page_count,)),
            )

        async def pdf_reorder_reverse(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            info = await document_service.inspect(artifact)
            if info.page_count is None:
                raise ValidationError("PDF page count is unavailable")
            return await document_service.reorder_pages(
                artifact,
                PageSelection(tuple(range(info.page_count, 0, -1))),
            )

        async def pdf_to_images(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.pdf_to_images(artifact)

        async def document_to_pdf(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.to_pdf(artifact)

        async def pdf_sign(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.sign_pdf(artifact, "Diva_Ai verified")

        async def image_to_pdf(
            artifact: Artifact,
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.images_to_pdf((artifact,))

        async def images_to_pdf(
            artifacts: tuple[Artifact, ...],
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.images_to_pdf(artifacts)

        async def pdf_merge(
            artifacts: tuple[Artifact, ...],
            progress: ProgressCallback,
        ) -> ContentSource:
            return await document_service.merge_pdf(artifacts)

        action_handlers.update(
            {
                MediaAction.DOCUMENT_INSPECT: document_inspect,
                MediaAction.PDF_SPLIT: pdf_split,
                MediaAction.PDF_EXTRACT_FIRST: pdf_extract_first,
                MediaAction.PDF_REMOVE_LAST: pdf_remove_last,
                MediaAction.PDF_REORDER_REVERSE: pdf_reorder_reverse,
                MediaAction.PDF_TO_IMAGES: pdf_to_images,
                MediaAction.DOCUMENT_TO_PDF: document_to_pdf,
                MediaAction.PDF_SIGN: pdf_sign,
                MediaAction.IMAGE_TO_PDF: image_to_pdf,
            }
        )
        multi_action_handlers.update(
            {
                MediaAction.IMAGE_TO_PDF: images_to_pdf,
                MediaAction.PDF_MERGE: pdf_merge,
            }
        )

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
        multi_action_handlers=multi_action_handlers,
        progress_notifier=TelegramMediaProgressNotifier(bot),
        trim_action_handlers=trim_action_handlers,
    )
    media_actions = QueuedMediaActions(durable_media)
    media_downloads = QueuedMediaDownloads(durable_media)
    text_result_policy = IntakePolicy(
        max_bytes=25 * 1024 * 1024,
        minimum_free_bytes=settings.minimum_free_disk_bytes,
        ttl=timedelta(hours=1),
        allowed_mime_types=frozenset(
            {"application/pdf", "application/zip", "image/png", "text/plain"}
        ),
    )
    external_ai_handlers: dict[str, DurableJobHandler] = {}
    transcription_gateway: QueuedTranscriptions | None = None
    transcription: TranscriptionService | None = None
    transcription_model = settings.transcription_model
    if settings.transcription_enabled:
        if settings.groq_api_key is not None:
            transcription_provider = OpenAITranscriptionProvider(
                settings.groq_api_key,
                endpoint=settings.groq_transcription_endpoint,
                proxy_url=settings.groq_proxy_url,
                provider_id="groq",
                supported_models=frozenset({settings.groq_transcription_model}),
                cost_microunits_per_minute=667,
            )
            transcription_model = settings.groq_transcription_model
        elif settings.openai_api_key is not None:
            transcription_provider = OpenAITranscriptionProvider(
                settings.openai_api_key,
                endpoint=settings.openai_transcription_endpoint,
                proxy_url=settings.openai_proxy_url,
            )
        else:
            raise ConfigurationError("no transcription provider is configured")
        transcription = TranscriptionService(
            lambda: SQLiteUnitOfWork(factory),
            (FFmpegSubtitleSource(store, process_runner),),
            FFmpegAudioPreparer(store, probe, process_runner),
            transcription_provider,
            clock,
            uuid4,
        )
        transcription_service = DurableTranscriptionService(
            lambda: SQLiteUnitOfWork(factory),
            durable_jobs,
            transcription,
            TranscriptExporter(),
            intake,
            delivery,
            capabilities,
            text_result_policy,
            clock,
            uuid4,
            model=transcription_model,
            ready_notifier=(
                TelegramTranscriptReadyNotifier(bot) if settings.knowledge_enabled else None
            ),
        )
        transcription_gateway = QueuedTranscriptions(transcription_service)
        external_ai_handlers["transcription"] = transcription_service.handle

    def url_audio_source(url: str) -> ContentSource:
        return audio_service.download(
            AudioDownloadCommand(
                url,
                settings.http_download_max_bytes,
                bitrate_kbps=128,
            )
        )

    comments_translator = None
    if settings.advanced_document_ai_enabled:
        comments_translator = CommentTranslationService(
            VersionedLanguageModelRouter(
                settings.advanced_routing_version,
                _language_model_routes(settings, frozenset({"comments.translate"})),
            ),
            model=settings.advanced_document_model,
        )

    url_content_service = DurableUrlContentService(
        lambda: SQLiteUnitOfWork(factory),
        durable_jobs,
        YtDlpPlatformContentProvider(
            process_runner,
            proxy_url=settings.media_proxy_url,
            youtube_cookies_file=settings.media_youtube_cookies_file,
        ),
        workflow,
        media_policy,
        url_audio_source,
        transcription,
        TranscriptExporter(),
        intake,
        delivery,
        capabilities,
        text_result_policy,
        clock,
        uuid4,
        model=transcription_model,
        comments_translator=comments_translator,
        ready_notifier=TelegramUrlContentReadyNotifier(
            bot,
            knowledge_enabled=settings.knowledge_enabled,
            comments_analysis_enabled=settings.advanced_document_ai_enabled,
        ),
    )
    url_content_gateway = QueuedUrlContent(url_content_service)
    if settings.transcription_enabled or comments_translator is not None:
        external_ai_handlers["url_content"] = url_content_service.handle

    text_export_service = DurableTextExportService(
        lambda: SQLiteUnitOfWork(factory),
        durable_jobs,
        store,
        TextDocumentExporter(),
        intake,
        delivery,
        capabilities,
        text_result_policy,
        clock,
        uuid4,
    )
    text_export_gateway = TextExportGateway(text_export_service)

    knowledge_gateway: QueuedKnowledge | None = None
    if settings.knowledge_enabled:
        knowledge_service = DurableKnowledgeService(
            lambda: SQLiteUnitOfWork(factory),
            durable_jobs,
            KnowledgeService(
                VersionedLanguageModelRouter(
                    settings.advanced_routing_version,
                    _language_model_routes(
                        settings,
                        frozenset({"summary", "summary_merge", "chapters", "grounded_answer"}),
                    ),
                ),
                model=settings.knowledge_model,
                budget=ModelBudget(),
            ),
            intake,
            delivery,
            capabilities,
            text_result_policy,
            clock,
            uuid4,
            text_delivery=text_delivery,
        )
        knowledge_gateway = QueuedKnowledge(knowledge_service)
        external_ai_handlers["knowledge"] = knowledge_service.handle

    advanced_gateway: QueuedAdvanced | None = None
    if (
        settings.ocr_enabled
        or settings.advanced_document_ai_enabled
        or settings.advanced_image_ai_enabled
    ):
        document_intelligence: DocumentIntelligenceService | None = None
        if settings.advanced_document_ai_enabled:
            language_router = VersionedLanguageModelRouter(
                settings.advanced_routing_version,
                _language_model_routes(
                    settings,
                    frozenset(
                        {
                            "document.understand",
                            "document.compare",
                            "document.extract",
                            "comments.analyze",
                            "comments.summarize",
                            "comments.answer",
                        }
                    ),
                ),
            )
            document_intelligence = DocumentIntelligenceService(
                language_router,
                model=settings.advanced_document_model,
            )
        image_intelligence: ImageAIService | None = None
        if settings.advanced_image_ai_enabled:
            image_routes: list[ImageProviderRoute] = []
            if (
                settings.cloudflare_api_token is not None
                and settings.cloudflare_account_id is not None
            ):
                image_routes.append(
                    ImageProviderRoute(
                        "cloudflare-flux-v1",
                        CloudflareImageProvider(
                            settings.cloudflare_api_token,
                            settings.cloudflare_account_id,
                            model=settings.cloudflare_image_model,
                        ),
                        frozenset({ImageAITask.GENERATE}),
                    )
                )
            if settings.replicate_api_token is not None:
                image_routes.append(
                    ImageProviderRoute(
                        "replicate-images-v1",
                        ReplicateImageProvider(
                            settings.replicate_api_token,
                            generation_model=settings.replicate_generation_model,
                            edit_model=settings.replicate_edit_model,
                        ),
                        frozenset(ImageAITask),
                    )
                )
            if settings.openai_api_key is not None:
                image_routes.append(
                    ImageProviderRoute(
                        "openai-images-v1",
                        OpenAIImageProvider(
                            settings.openai_api_key,
                            base_url=settings.openai_images_endpoint,
                            proxy_url=settings.openai_proxy_url,
                        ),
                        frozenset(ImageAITask),
                    )
                )
            if not image_routes:
                raise ConfigurationError("no image AI provider is configured")
            image_router = VersionedImageAIRouter(
                settings.advanced_routing_version,
                image_routes,
            )
            image_intelligence = ImageAIService(
                image_router,
                model=settings.image_ai_model,
            )
        advanced_service = DurableAdvancedService(
            lambda: SQLiteUnitOfWork(factory),
            durable_jobs,
            billing,
            usage,
            LocalOCRProvider(store, process_runner),
            document_intelligence,
            image_intelligence,
            store,
            intake,
            delivery,
            capabilities,
            text_result_policy,
            clock,
            uuid4,
            enforce_entitlement=settings.billing_enabled,
            text_delivery=text_delivery,
        )
        advanced_gateway = QueuedAdvanced(advanced_service)
        external_ai_handlers["advanced"] = advanced_service.handle

    external_ai_worker: DurableJobWorker | None = None
    if external_ai_handlers:
        external_ai_worker = DurableJobWorker(
            durable_jobs,
            external_ai_handlers,
            queue="external_ai",
            worker_id=f"{socket.gethostname()}:{os.getpid()}:external-ai",
            claim_policy=ClaimPolicy(
                lease_for=timedelta(seconds=60),
                per_user_limit=1,
                resource_limits={ResourceClass.EXTERNAL_AI: 1},
            ),
            heartbeat_interval_seconds=20,
            controller=job_controller,
            telemetry=job_telemetry,
            failure_observer=failure_notifier,
        )
    media_trim_sessions = MediaTrimSessions()
    media_cover_sessions = MediaCoverSessions()
    url_trim_sessions = UrlTrimSessions()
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
            transcription_gateway,
            advanced_gateway,
            media_cover_sessions,
        ),
        enabled=settings.telegram_file_intake_enabled,
    )
    registry.register(
        "video",
        build_media_router(
            "video",
            shell,
            media_actions,
            presenter,
            trim_sessions=media_trim_sessions,
            cover_sessions=media_cover_sessions,
        ),
        enabled=settings.video_enabled,
    )
    registry.register(
        "audio",
        build_media_router(
            "audio",
            shell,
            media_actions,
            presenter,
            trim_sessions=media_trim_sessions,
            cover_sessions=media_cover_sessions,
        ),
        enabled=settings.audio_enabled,
    )
    registry.register(
        "image",
        build_media_router("image", shell, media_actions, presenter),
        enabled=settings.image_enabled,
    )
    registry.register(
        "document",
        build_media_router("document", shell, media_actions, presenter),
        enabled=settings.document_enabled,
    )
    registry.register(
        "zz_friendly_input",
        build_input_router(
            media_downloads,
            presenter,
            url_content_gateway,
            actions=media_actions,
            media_trim_sessions=media_trim_sessions,
            media_cover_sessions=media_cover_sessions,
            trim_sessions=url_trim_sessions,
        ),
        enabled=settings.telegram_common_enabled,
    )
    if transcription_gateway is not None:
        registry.register(
            "transcription",
            build_transcription_router(
                transcription_gateway,
                presenter,
                text_export_gateway,
            ),
            enabled=True,
        )
    ai_conversation_sessions = AIConversationSessions()
    if knowledge_gateway is not None:
        registry.register(
            "knowledge",
            build_knowledge_router(knowledge_gateway, presenter, ai_conversation_sessions),
            enabled=True,
        )
    if advanced_gateway is not None:
        registry.register(
            "advanced",
            build_advanced_router(advanced_gateway, presenter, ai_conversation_sessions),
            enabled=True,
        )
    if direct_chat_routes:
        registry.register(
            "zy_direct_chat",
            build_direct_chat_router(
                DirectChatService(VersionedChatModelRouter("direct-chat-v1", direct_chat_routes)),
                presenter,
                ai_conversation_sessions,
                pending_inputs=(url_trim_sessions, media_trim_sessions),
            ),
            enabled=True,
        )

    dispatcher = Dispatcher()
    flood_protection = TelegramFloodProtectionMiddleware(
        user_rate_per_minute=settings.telegram_user_rate_per_minute,
        user_burst=settings.telegram_user_rate_burst,
        global_rate_per_minute=settings.telegram_global_rate_per_minute,
        global_burst=settings.telegram_global_rate_burst,
    )
    dispatcher.message.outer_middleware(flood_protection)
    dispatcher.callback_query.outer_middleware(flood_protection)
    dispatcher.pre_checkout_query.outer_middleware(flood_protection)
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
            ResourceClass.EXTERNAL_AI: 1,
            ResourceClass.CPU_DOCUMENTS: 1,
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
            telemetry=job_telemetry,
            failure_observer=failure_notifier,
        ),
        DurableJobWorker(
            durable_jobs,
            {"media": durable_media.handle, "url_content": url_content_service.handle},
            queue="network",
            worker_id=f"{worker_prefix}:network:1",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
            telemetry=job_telemetry,
            failure_observer=failure_notifier,
        ),
        DurableJobWorker(
            durable_jobs,
            {
                "media": durable_media.handle,
                "text_export": text_export_service.handle,
            },
            queue="documents_cpu",
            worker_id=f"{worker_prefix}:documents",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
            telemetry=job_telemetry,
            failure_observer=failure_notifier,
        ),
        DurableJobWorker(
            durable_jobs,
            {"media": durable_media.handle, "url_content": url_content_service.handle},
            queue="network",
            worker_id=f"{worker_prefix}:network:2",
            claim_policy=claim_policy,
            heartbeat_interval_seconds=20,
            controller=job_controller,
            telemetry=job_telemetry,
            failure_observer=failure_notifier,
        ),
    )
    workers: list[BackgroundService] = [cleanup_worker, *media_workers]
    if external_ai_worker is not None:
        workers.append(external_ai_worker)
    return TelegramApplication(
        bot,
        dispatcher,
        tuple(workers),
        update_concurrency_limit=settings.telegram_update_concurrency,
    )


def _language_model_routes(
    settings: Settings,
    tasks: frozenset[str],
) -> tuple[LanguageModelRoute, ...]:
    routes: list[LanguageModelRoute] = []
    if settings.openrouter_api_key is not None:
        routes.append(
            LanguageModelRoute(
                "openrouter-deepseek-v1",
                OpenAICompatibleStructuredLanguageModel(
                    settings.openrouter_api_key,
                    provider_id="openrouter-deepseek",
                    endpoint=settings.openrouter_chat_endpoint,
                    model=settings.openrouter_language_model,
                    timeout_seconds=90,
                    proxy_url=settings.openrouter_proxy_url,
                    input_microunits_per_million_tokens=75_000,
                    output_microunits_per_million_tokens=300_000,
                    reasoning_effort="low",
                ),
                tasks,
            )
        )
    if settings.groq_api_key is not None:
        routes.append(
            LanguageModelRoute(
                "groq-v1",
                OpenAICompatibleStructuredLanguageModel(
                    settings.groq_api_key,
                    provider_id="groq",
                    endpoint=settings.groq_chat_endpoint,
                    model=settings.groq_language_model,
                    proxy_url=settings.groq_proxy_url,
                    input_microunits_per_million_tokens=75_000,
                    output_microunits_per_million_tokens=300_000,
                ),
                tasks,
            )
        )
    if settings.cloudflare_api_token is not None and settings.cloudflare_account_id is not None:
        routes.append(
            LanguageModelRoute(
                "cloudflare-v1",
                OpenAICompatibleStructuredLanguageModel(
                    settings.cloudflare_api_token,
                    provider_id="cloudflare-workers-ai",
                    endpoint=(
                        "https://api.cloudflare.com/client/v4/accounts/"
                        f"{settings.cloudflare_account_id}/ai/v1/chat/completions"
                    ),
                    model=settings.cloudflare_language_model,
                ),
                tasks,
            )
        )
    if settings.gemini_api_key is not None:
        routes.append(
            LanguageModelRoute(
                "gemini-v1",
                OpenAICompatibleStructuredLanguageModel(
                    settings.gemini_api_key,
                    provider_id="gemini",
                    endpoint=settings.gemini_chat_endpoint,
                    model=settings.gemini_language_model,
                    proxy_url=settings.gemini_proxy_url,
                    input_microunits_per_million_tokens=300_000,
                    output_microunits_per_million_tokens=2_500_000,
                ),
                tasks,
            )
        )
    if settings.openai_api_key is not None:
        routes.append(
            LanguageModelRoute(
                "openai-v1",
                OpenAIStructuredLanguageModel(
                    settings.openai_api_key,
                    endpoint=settings.openai_responses_endpoint,
                    proxy_url=settings.openai_proxy_url,
                ),
                tasks,
            )
        )
    if not routes:
        raise ConfigurationError("no structured language model provider is configured")
    return tuple(routes)


def _direct_chat_routes(settings: Settings) -> tuple[ChatModelRoute, ...]:
    """Prefer free conversational quotas; reserve DeepSeek for material analysis."""
    routes: list[ChatModelRoute] = []
    if settings.groq_api_key is not None:
        routes.append(
            ChatModelRoute(
                "groq-free-v1",
                OpenAICompatibleChatModel(
                    settings.groq_api_key,
                    provider_id="groq",
                    endpoint=settings.groq_chat_endpoint,
                    model=settings.groq_language_model,
                    proxy_url=settings.groq_proxy_url,
                    reasoning_effort="low",
                ),
            )
        )
    if settings.cloudflare_api_token is not None and settings.cloudflare_account_id is not None:
        routes.append(
            ChatModelRoute(
                "cloudflare-free-v1",
                OpenAICompatibleChatModel(
                    settings.cloudflare_api_token,
                    provider_id="cloudflare-workers-ai",
                    endpoint=(
                        "https://api.cloudflare.com/client/v4/accounts/"
                        f"{settings.cloudflare_account_id}/ai/v1/chat/completions"
                    ),
                    model=settings.cloudflare_language_model,
                ),
            )
        )
    if settings.gemini_api_key is not None:
        routes.append(
            ChatModelRoute(
                "gemini-free-v1",
                OpenAICompatibleChatModel(
                    settings.gemini_api_key,
                    provider_id="gemini",
                    endpoint=settings.gemini_chat_endpoint,
                    model=settings.gemini_language_model,
                    proxy_url=settings.gemini_proxy_url,
                ),
            )
        )
    if settings.openrouter_api_key is not None:
        routes.append(
            ChatModelRoute(
                "openrouter-deepseek-fallback-v1",
                OpenAICompatibleChatModel(
                    settings.openrouter_api_key,
                    provider_id="openrouter-deepseek",
                    endpoint=settings.openrouter_chat_endpoint,
                    model=settings.openrouter_language_model,
                    timeout_seconds=90,
                    proxy_url=settings.openrouter_proxy_url,
                ),
            )
        )
    return tuple(routes)
