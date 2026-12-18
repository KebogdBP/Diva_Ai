"""Telegram-safe media action orchestration over typed module handlers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.file_intake import IntakePolicy
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import ContentSource, DeliveryTarget
from diva.application.ports.media import ProgressCallback
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import (
    CapabilityDisabledError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import TimeRange
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]
type MediaActionHandler = Callable[[Artifact, ProgressCallback], Awaitable[ContentSource]]
type TrimMediaActionHandler = Callable[
    [Artifact, TimeRange, ProgressCallback], Awaitable[ContentSource]
]
type MultiMediaActionHandler = Callable[
    [tuple[Artifact, ...], ProgressCallback], Awaitable[ContentSource]
]
type MediaDownloadHandler = Callable[
    [str, int | None, int | None, TimeRange | None, ProgressCallback], Awaitable[ContentSource]
]

_AUDIO_DOWNLOAD_MODULES = frozenset({"audio", "audio_playlist"})


class MediaAction(StrEnum):
    VIDEO_CONVERT = "vc"
    VIDEO_TO_MP4 = "v4"
    VIDEO_TO_WEBM = "vw"
    VIDEO_TO_MOV = "vo"
    VIDEO_TO_MKV = "vk"
    VIDEO_COVER = "vx"
    VIDEO_TRIM = "vt"
    VIDEO_GIF = "vg"
    AUDIO_EXTRACT = "ae"
    AUDIO_CONVERT = "ac"
    AUDIO_TO_MP3 = "a3"
    AUDIO_TO_WAV = "aw"
    AUDIO_TO_M4A = "a4"
    AUDIO_TO_FLAC = "af"
    AUDIO_TO_OGG = "ao"
    AUDIO_TO_OPUS = "ap"
    AUDIO_COVER = "ax"
    AUDIO_COMPRESS = "az"
    AUDIO_TRIM = "at"
    IMAGE_INSPECT = "ii"
    IMAGE_RESIZE = "ir"
    IMAGE_COMPRESS = "ic"
    IMAGE_CONVERT = "iv"
    IMAGE_CROP = "ix"
    IMAGE_ROTATE = "io"
    IMAGE_STRIP_METADATA = "is"
    IMAGE_TO_PDF = "ip"
    DOCUMENT_INSPECT = "di"
    PDF_SPLIT = "ds"
    PDF_EXTRACT_FIRST = "de"
    PDF_REMOVE_LAST = "dm"
    PDF_REORDER_REVERSE = "dr"
    PDF_TO_IMAGES = "dp"
    DOCUMENT_TO_PDF = "dt"
    PDF_SIGN = "dg"
    PDF_MERGE = "mg"
    MENU_BACK = "mb"


MEDIA_ACTION_CAPABILITIES = {
    MediaAction.VIDEO_CONVERT: "video.convert",
    MediaAction.VIDEO_TO_MP4: "video.convert",
    MediaAction.VIDEO_TO_WEBM: "video.convert",
    MediaAction.VIDEO_TO_MOV: "video.convert",
    MediaAction.VIDEO_TO_MKV: "video.convert",
    MediaAction.VIDEO_COVER: "video.convert",
    MediaAction.VIDEO_TRIM: "video.trim",
    MediaAction.VIDEO_GIF: "video.gif",
    MediaAction.AUDIO_EXTRACT: "audio.extract_from_video",
    MediaAction.AUDIO_CONVERT: "audio.convert",
    MediaAction.AUDIO_TO_MP3: "audio.convert",
    MediaAction.AUDIO_TO_WAV: "audio.convert",
    MediaAction.AUDIO_TO_M4A: "audio.convert",
    MediaAction.AUDIO_TO_FLAC: "audio.convert",
    MediaAction.AUDIO_TO_OGG: "audio.convert",
    MediaAction.AUDIO_TO_OPUS: "audio.convert",
    MediaAction.AUDIO_COVER: "audio.convert",
    MediaAction.AUDIO_COMPRESS: "audio.compress",
    MediaAction.AUDIO_TRIM: "audio.trim",
    MediaAction.IMAGE_INSPECT: "image.inspect",
    MediaAction.IMAGE_RESIZE: "image.resize",
    MediaAction.IMAGE_COMPRESS: "image.compress",
    MediaAction.IMAGE_CONVERT: "image.convert",
    MediaAction.IMAGE_CROP: "image.crop",
    MediaAction.IMAGE_ROTATE: "image.rotate",
    MediaAction.IMAGE_STRIP_METADATA: "image.strip_metadata",
    MediaAction.IMAGE_TO_PDF: "document.images_to_pdf",
    MediaAction.DOCUMENT_INSPECT: "document.inspect",
    MediaAction.PDF_SPLIT: "document.split_pdf",
    MediaAction.PDF_EXTRACT_FIRST: "document.extract_pages",
    MediaAction.PDF_REMOVE_LAST: "document.remove_pages",
    MediaAction.PDF_REORDER_REVERSE: "document.reorder_pages",
    MediaAction.PDF_TO_IMAGES: "document.pdf_to_images",
    MediaAction.DOCUMENT_TO_PDF: "document.to_pdf",
    MediaAction.PDF_SIGN: "document.sign_pdf",
    MediaAction.PDF_MERGE: "document.merge_pdf",
}
_VIDEO_ACTIONS = (
    MediaAction.VIDEO_CONVERT,
    MediaAction.VIDEO_TO_MP4,
    MediaAction.VIDEO_TO_WEBM,
    MediaAction.VIDEO_TO_MOV,
    MediaAction.VIDEO_TO_MKV,
    MediaAction.VIDEO_COVER,
    MediaAction.VIDEO_TRIM,
    MediaAction.VIDEO_GIF,
    MediaAction.AUDIO_EXTRACT,
)
_AUDIO_ACTIONS = (
    MediaAction.AUDIO_CONVERT,
    MediaAction.AUDIO_TO_MP3,
    MediaAction.AUDIO_TO_WAV,
    MediaAction.AUDIO_TO_M4A,
    MediaAction.AUDIO_TO_FLAC,
    MediaAction.AUDIO_TO_OGG,
    MediaAction.AUDIO_TO_OPUS,
    MediaAction.AUDIO_COVER,
    MediaAction.AUDIO_COMPRESS,
    MediaAction.AUDIO_TRIM,
)
TRIM_MEDIA_ACTIONS = frozenset({MediaAction.VIDEO_TRIM, MediaAction.AUDIO_TRIM})
COVER_MEDIA_ACTIONS = frozenset({MediaAction.VIDEO_COVER, MediaAction.AUDIO_COVER})
_IMAGE_ACTIONS = (
    MediaAction.IMAGE_INSPECT,
    MediaAction.IMAGE_RESIZE,
    MediaAction.IMAGE_COMPRESS,
    MediaAction.IMAGE_CONVERT,
    MediaAction.IMAGE_CROP,
    MediaAction.IMAGE_ROTATE,
    MediaAction.IMAGE_STRIP_METADATA,
    MediaAction.IMAGE_TO_PDF,
)
_PDF_ACTIONS = (
    MediaAction.DOCUMENT_INSPECT,
    MediaAction.PDF_SPLIT,
    MediaAction.PDF_EXTRACT_FIRST,
    MediaAction.PDF_REMOVE_LAST,
    MediaAction.PDF_REORDER_REVERSE,
    MediaAction.PDF_TO_IMAGES,
    MediaAction.PDF_SIGN,
)
_DOCUMENT_ACTIONS = (
    MediaAction.DOCUMENT_INSPECT,
    MediaAction.DOCUMENT_TO_PDF,
)


@dataclass(frozen=True, slots=True)
class MediaActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool = False


class MediaActionGateway(Protocol):
    def available_actions(self, artifact: Artifact) -> tuple[MediaAction, ...]: ...

    async def execute(
        self,
        action: MediaAction,
        artifact_id: ArtifactId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        progress: ProgressCallback | None = None,
        time_range: TimeRange | None = None,
    ) -> MediaActionResult: ...

    async def execute_many(
        self,
        action: MediaAction,
        artifact_ids: tuple[ArtifactId, ...],
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        progress: ProgressCallback | None = None,
    ) -> MediaActionResult: ...


class MediaDownloadGateway(Protocol):
    async def source_url(
        self,
        operation_id: OperationId,
        *,
        owner_user_id: UserId,
    ) -> str | None: ...

    async def execute(
        self,
        module: str,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        video_height: int | None = None,
        audio_bitrate_kbps: int | None = None,
        time_range: TimeRange | None = None,
        progress: ProgressCallback | None = None,
    ) -> MediaActionResult: ...


def supported_media_actions(artifact: Artifact) -> tuple[MediaAction, ...]:
    if artifact.kind is ArtifactKind.VIDEO:
        return _VIDEO_ACTIONS
    if artifact.kind is ArtifactKind.AUDIO:
        return _AUDIO_ACTIONS
    if artifact.kind is ArtifactKind.IMAGE:
        return _IMAGE_ACTIONS
    if artifact.kind is ArtifactKind.DOCUMENT:
        return _PDF_ACTIONS if artifact.mime_type == "application/pdf" else _DOCUMENT_ACTIONS
    if artifact.kind is ArtifactKind.TEXT:
        return _DOCUMENT_ACTIONS
    return ()


class MediaActionService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        workflow: MediaWorkflow,
        handlers: Mapping[MediaAction, MediaActionHandler],
        policy: IntakePolicy,
        clock: Clock,
        trim_handlers: Mapping[MediaAction, TrimMediaActionHandler] | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._workflow = workflow
        self._handlers = dict(handlers)
        self._policy = policy
        self._clock = clock
        self._trim_handlers = dict(trim_handlers or {})

    def available_actions(self, artifact: Artifact) -> tuple[MediaAction, ...]:
        candidates = supported_media_actions(artifact)
        return tuple(
            action
            for action in candidates
            if action in self._handlers or action in self._trim_handlers
        )

    async def execute(
        self,
        action: MediaAction,
        artifact_id: ArtifactId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        progress: ProgressCallback | None = None,
        time_range: TimeRange | None = None,
    ) -> MediaActionResult:
        artifact = self._artifact(artifact_id, owner_user_id)
        if action not in supported_media_actions(artifact):
            raise UnsupportedInputError("media action does not support this artifact")
        if action in TRIM_MEDIA_ACTIONS:
            if time_range is None:
                raise ValidationError("trim action requires a time range")
            try:
                trim_handler = self._trim_handlers[action]
            except KeyError as error:
                raise CapabilityDisabledError("media action is disabled") from error

            async def source_factory(progress: ProgressCallback) -> ContentSource:
                return await trim_handler(artifact, time_range, progress)

        else:
            if time_range is not None:
                raise ValidationError("time range is only supported for trim actions")
            try:
                handler = self._handlers[action]
            except KeyError as error:
                raise CapabilityDisabledError("media action is disabled") from error

            async def source_factory(progress: ProgressCallback) -> ContentSource:
                return await handler(artifact, progress)

        result = await self._workflow.execute(
            source_factory,
            owner_user_id=owner_user_id,
            idempotency_key=idempotency_key,
            capability_id=MEDIA_ACTION_CAPABILITIES[action],
            target=DeliveryTarget(chat_id),
            policy=self._policy,
            progress_callback=progress,
        )
        return MediaActionResult(result.operation_id, result.duplicate)

    def _artifact(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("media artifact does not exist or has expired")
        return artifact


class MediaDownloadService:
    """Run URL downloads through the same persisted media workflow as file actions."""

    def __init__(
        self,
        workflow: MediaWorkflow,
        handlers: Mapping[str, MediaDownloadHandler],
        policy: IntakePolicy,
    ) -> None:
        self._workflow = workflow
        self._handlers = dict(handlers)
        self._policy = policy

    async def execute(
        self,
        module: str,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        video_height: int | None = None,
        audio_bitrate_kbps: int | None = None,
        time_range: TimeRange | None = None,
        progress: ProgressCallback | None = None,
    ) -> MediaActionResult:
        capability_id = _download_capability_id(module)
        try:
            handler = self._handlers[module]
        except KeyError as error:
            raise CapabilityDisabledError("media download is disabled") from error

        video_height, audio_bitrate_kbps = normalized_download_quality(
            module, video_height, audio_bitrate_kbps
        )
        _validate_download_time_range(module, time_range)

        async def source_factory(progress: ProgressCallback) -> ContentSource:
            return await handler(url, video_height, audio_bitrate_kbps, time_range, progress)

        result = await self._workflow.execute(
            source_factory,
            owner_user_id=owner_user_id,
            idempotency_key=idempotency_key,
            capability_id=capability_id,
            target=DeliveryTarget(chat_id),
            policy=self._policy,
            progress_callback=progress,
        )
        return MediaActionResult(result.operation_id, result.duplicate)


def normalized_download_quality(
    module: str,
    video_height: int | None,
    audio_bitrate_kbps: int | None,
) -> tuple[int | None, int | None]:
    if video_height is None and audio_bitrate_kbps is None:
        if module == "video":
            video_height = 720
        elif module in _AUDIO_DOWNLOAD_MODULES:
            audio_bitrate_kbps = 192
    if module == "video" and (
        video_height not in {480, 720, 1080} or audio_bitrate_kbps is not None
    ):
        raise UnsupportedInputError("video download quality is invalid")
    if module in _AUDIO_DOWNLOAD_MODULES and (
        audio_bitrate_kbps not in {128, 192, 320} or video_height is not None
    ):
        raise UnsupportedInputError("audio download quality is invalid")
    return video_height, audio_bitrate_kbps


def _download_capability_id(module: str) -> str:
    return "audio.download" if module == "audio_playlist" else f"{module}.download"


def _validate_download_time_range(module: str, time_range: TimeRange | None) -> None:
    if time_range is not None and module not in {"video", "audio"}:
        raise UnsupportedInputError("download trimming is only supported for media")
