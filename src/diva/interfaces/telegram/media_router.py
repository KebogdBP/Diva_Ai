"""Telegram menus and callbacks for typed media actions."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.application.media_actions import (
    COVER_MEDIA_ACTIONS,
    TRIM_MEDIA_ACTIONS,
    MediaAction,
    MediaActionGateway,
    MediaDownloadGateway,
)
from diva.application.ports.media import ProgressCallback
from diva.application.session_service import TelegramShell
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, UserId
from diva.core.media import MediaProgress, TimeRange
from diva.intelligence.durable import TranscriptionGateway
from diva.intelligence.durable_advanced import AdvancedGateway, AdvancedTask
from diva.intelligence.exports import TranscriptExportFormat
from diva.interfaces.telegram.callback_codec import (
    AdvancedCallback,
    MediaCallback,
    TranscriptionCallback,
    decode_media_callback,
    encode_advanced_callback,
    encode_media_callback,
    encode_transcription_callback,
)
from diva.interfaces.telegram.download_menus import (
    audio_quality_keyboard,
    contains_playlist_reference,
    trim_cancel_keyboard,
    video_quality_keyboard,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter, accepted_message

_LABELS = {
    "video.inspect": "анализ",
    "video.download": "загрузка по ссылке",
    "video.convert": "конвертация",
    "video.trim": "обрезка",
    "video.gif": "GIF",
    "audio.inspect": "анализ",
    "audio.download": "загрузка по ссылке",
    "audio.extract_from_video": "извлечение из видео",
    "audio.convert": "конвертация",
    "audio.compress": "сжатие",
    "audio.trim": "обрезка",
    "image.inspect": "анализ",
    "image.resize": "изменение размера",
    "image.compress": "сжатие",
    "image.convert": "конвертация",
    "image.crop": "обрезка",
    "image.rotate": "поворот",
    "image.strip_metadata": "очистка метаданных",
    "document.inspect": "анализ",
    "document.merge_pdf": "объединение PDF",
    "document.split_pdf": "разделение PDF",
    "document.extract_pages": "извлечение страниц",
    "document.remove_pages": "удаление страниц",
    "document.reorder_pages": "перестановка страниц",
    "document.pdf_to_images": "PDF в изображения",
    "document.images_to_pdf": "изображения в PDF",
    "document.to_pdf": "DOCX/TXT в PDF",
    "document.sign_pdf": "визуальная подпись",
}
_ACTION_LABELS = {
    MediaAction.VIDEO_CONVERT: "🔄 Конвертировать видео",
    MediaAction.VIDEO_COVER: "🖼 Добавить обложку",
    MediaAction.VIDEO_TRIM: "✂️ Обрезать видео",
    MediaAction.VIDEO_GIF: "🎞 Сделать GIF (5 секунд)",
    MediaAction.AUDIO_EXTRACT: "🎧 Извлечь MP3",
    MediaAction.AUDIO_CONVERT: "🔄 Конвертировать аудио",
    MediaAction.AUDIO_COVER: "🖼 Добавить обложку",
    MediaAction.AUDIO_COMPRESS: "🗜 Сжать MP3",
    MediaAction.AUDIO_TRIM: "✂️ Обрезать аудио",
    MediaAction.IMAGE_INSPECT: "ℹ️ Показать свойства",
    MediaAction.IMAGE_RESIZE: "📐 Уменьшить до 1280 px",
    MediaAction.IMAGE_COMPRESS: "🗜 Сжать изображение",
    MediaAction.IMAGE_CONVERT: "🖼 Конвертировать в WebP",
    MediaAction.IMAGE_CROP: "✂️ Квадрат по центру",
    MediaAction.IMAGE_ROTATE: "↪️ Повернуть на 90°",
    MediaAction.IMAGE_STRIP_METADATA: "🧹 Удалить метаданные",
    MediaAction.IMAGE_TO_PDF: "📄 Превратить в PDF",
    MediaAction.DOCUMENT_INSPECT: "ℹ️ Показать свойства",
    MediaAction.PDF_SPLIT: "✂️ Разделить на страницы",
    MediaAction.PDF_EXTRACT_FIRST: "1️⃣ Извлечь первую страницу",
    MediaAction.PDF_REMOVE_LAST: "🗑 Удалить последнюю страницу",
    MediaAction.PDF_REORDER_REVERSE: "🔄 Обратный порядок страниц",
    MediaAction.PDF_TO_IMAGES: "🖼 Страницы в PNG",
    MediaAction.DOCUMENT_TO_PDF: "📄 Конвертировать в PDF",
    MediaAction.PDF_SIGN: "✍️ Добавить подпись Diva_Ai",
}
_VIDEO_FORMAT_ACTIONS = (
    (MediaAction.VIDEO_TO_MP4, "MP4"),
    (MediaAction.VIDEO_TO_WEBM, "WebM"),
    (MediaAction.VIDEO_TO_MOV, "MOV"),
    (MediaAction.VIDEO_TO_MKV, "MKV"),
)
_AUDIO_FORMAT_ACTIONS = (
    (MediaAction.AUDIO_TO_MP3, "MP3"),
    (MediaAction.AUDIO_TO_WAV, "WAV"),
    (MediaAction.AUDIO_TO_M4A, "M4A"),
    (MediaAction.AUDIO_TO_FLAC, "FLAC"),
    (MediaAction.AUDIO_TO_OGG, "OGG"),
    (MediaAction.AUDIO_TO_OPUS, "OPUS"),
)
_ADVANCED_ACTION_LABELS = {
    AdvancedTask.OCR: "🔤 Распознать текст (OCR)",
    AdvancedTask.UNDERSTAND: "🧠 Понять документ",
    AdvancedTask.UPSCALE: "✨ Улучшить качество AI",
    AdvancedTask.REMOVE_BACKGROUND: "🪄 Удалить фон AI",
    AdvancedTask.STYLE: "🎨 Стилизовать изображение AI",
}


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


@dataclass(slots=True)
class PendingMediaTrim:
    action: MediaAction
    artifact_id: ArtifactId
    source_message_id: int
    expires_at: float
    start_ms: int | None = None


@dataclass(slots=True)
class PendingMediaCover:
    action: MediaAction
    artifact_id: ArtifactId
    expires_at: float


class MediaTrimSessions:
    """Bounded conversational state for uploaded audio/video trim choices."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 30 * 60,
        max_sessions: int = 1_000,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_sessions <= 0:
            raise ValueError("media trim session limits must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], PendingMediaTrim] = {}

    def begin(
        self,
        user_id: UserId,
        chat_id: ChatId,
        *,
        action: MediaAction,
        artifact_id: ArtifactId,
        source_message_id: int,
    ) -> None:
        if action not in TRIM_MEDIA_ACTIONS:
            raise ValueError("media trim session requires a trim action")
        self._purge_expired()
        if len(self._items) >= self._max_sessions:
            oldest = min(self._items, key=lambda key: self._items[key].expires_at)
            self._items.pop(oldest)
        self._items[(user_id.value, chat_id.value)] = PendingMediaTrim(
            action,
            artifact_id,
            source_message_id,
            self._monotonic() + self._ttl_seconds,
        )

    def get(self, user_id: UserId, chat_id: ChatId) -> PendingMediaTrim | None:
        self._purge_expired()
        return self._items.get((user_id.value, chat_id.value))

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        self._items.pop((user_id.value, chat_id.value), None)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        for key in [key for key, item in self._items.items() if item.expires_at <= now]:
            self._items.pop(key)


class MediaCoverSessions:
    """Bounded state while Diva waits for an artwork image."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 30 * 60,
        max_sessions: int = 1_000,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_sessions <= 0:
            raise ValueError("media cover session limits must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], PendingMediaCover] = {}

    def begin(
        self,
        user_id: UserId,
        chat_id: ChatId,
        *,
        action: MediaAction,
        artifact_id: ArtifactId,
    ) -> None:
        if action not in COVER_MEDIA_ACTIONS:
            raise ValueError("media cover session requires a cover action")
        self._purge_expired()
        if len(self._items) >= self._max_sessions:
            oldest = min(self._items, key=lambda key: self._items[key].expires_at)
            self._items.pop(oldest)
        self._items[(user_id.value, chat_id.value)] = PendingMediaCover(
            action,
            artifact_id,
            self._monotonic() + self._ttl_seconds,
        )

    def get(self, user_id: UserId, chat_id: ChatId) -> PendingMediaCover | None:
        self._purge_expired()
        return self._items.get((user_id.value, chat_id.value))

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        self._items.pop((user_id.value, chat_id.value), None)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        for key in [key for key, item in self._items.items() if item.expires_at <= now]:
            self._items.pop(key)


class TelegramProgressReporter:
    """Throttle Telegram message edits while always publishing completion."""

    def __init__(
        self,
        edit_text: Callable[[str], Awaitable[object]],
        *,
        monotonic: Callable[[], float] = time.monotonic,
        minimum_interval_seconds: float = 2.0,
        minimum_fraction_delta: float = 0.05,
    ) -> None:
        if minimum_interval_seconds < 0 or not 0 < minimum_fraction_delta <= 1:
            raise ValueError("invalid Telegram progress throttle")
        self._edit_text = edit_text
        self._monotonic = monotonic
        self._minimum_interval_seconds = minimum_interval_seconds
        self._minimum_fraction_delta = minimum_fraction_delta
        self._last_time = monotonic()
        self._last_fraction = 0.0

    async def report(self, value: MediaProgress) -> None:
        now = self._monotonic()
        complete = value.fraction >= 1.0
        enough_time = now - self._last_time >= self._minimum_interval_seconds
        enough_progress = value.fraction - self._last_fraction >= self._minimum_fraction_delta
        if not complete and not (enough_time and enough_progress):
            return
        self._last_time = now
        self._last_fraction = value.fraction
        await self._edit_text(f"✨ Я обрабатываю материал: {value.fraction:.0%}")


def media_actions_keyboard(
    artifact: Artifact,
    service: MediaActionGateway,
    transcriptions: TranscriptionGateway | None = None,
    advanced: AdvancedGateway | None = None,
) -> InlineKeyboardMarkup | None:
    available = tuple(
        action for action in service.available_actions(artifact) if action in _ACTION_LABELS
    )
    transcription_available = transcriptions is not None and transcriptions.available(artifact)
    advanced_tasks = (
        ()
        if advanced is None
        else tuple(
            task for task in advanced.available_tasks(artifact) if task in _ADVANCED_ACTION_LABELS
        )
    )
    if not available and not transcription_available and not advanced_tasks:
        return None
    rows = [
        [
            InlineKeyboardButton(
                text=_ACTION_LABELS[action],
                callback_data=encode_media_callback(MediaCallback(action, artifact.id)),
            )
        ]
        for action in available
    ]
    if transcription_available:
        outputs = (
            (TranscriptExportFormat.TXT,)
            if artifact.kind is ArtifactKind.AUDIO
            else tuple(TranscriptExportFormat)
        )
        rows.extend(
            [
                InlineKeyboardButton(
                    text=(
                        "📝 Сделать транскрипт"
                        if artifact.kind is ArtifactKind.AUDIO
                        else f"📝 Транскрипт {output.value.upper()}"
                    ),
                    callback_data=encode_transcription_callback(
                        TranscriptionCallback(output, artifact.id)
                    ),
                )
            ]
            for output in outputs
        )
    rows.extend(
        [
            InlineKeyboardButton(
                text=_ADVANCED_ACTION_LABELS[task],
                callback_data=encode_advanced_callback(AdvancedCallback(task, artifact.id)),
            )
        ]
        for task in advanced_tasks
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def conversion_formats_keyboard(
    artifact_id: ArtifactId,
    *,
    audio: bool,
) -> InlineKeyboardMarkup:
    formats = _AUDIO_FORMAT_ACTIONS if audio else _VIDEO_FORMAT_ACTIONS
    rows = [
        [
            InlineKeyboardButton(
                text=f"{('🎵' if audio else '🎬')} {label}",
                callback_data=encode_media_callback(MediaCallback(action, artifact_id)),
            )
            for action, label in formats[index : index + 2]
        ]
        for index in range(0, len(formats), 2)
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=encode_media_callback(
                    MediaCallback(MediaAction.MENU_BACK, artifact_id)
                ),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def handle_media_callback(
    callback: CallbackQuery,
    actions: MediaActionGateway,
    user_id: UserId,
    chat_id: ChatId,
    trim_sessions: MediaTrimSessions | None = None,
    cover_sessions: MediaCoverSessions | None = None,
) -> None:
    if callback.data is None:
        raise ValidationError("media callback has no data")
    payload = decode_media_callback(callback.data)
    if payload.action is MediaAction.MENU_BACK:
        if not isinstance(callback.message, Message):
            raise ValidationError("media action message is unavailable")
        await callback.answer("Вернулась к файлу 💜")
        await callback.message.edit_text(
            "↩️ Я вернулась к исходному файлу. Основные кнопки остались в сообщении выше ✨"
        )
        return
    if payload.action in {MediaAction.VIDEO_CONVERT, MediaAction.AUDIO_CONVERT}:
        if not isinstance(callback.message, Message):
            raise ValidationError("media action message is unavailable")
        audio = payload.action is MediaAction.AUDIO_CONVERT
        await callback.answer("Выберите формат ✨")
        await callback.message.answer(
            (
                "🎧 В какой формат конвертировать аудио?"
                if audio
                else "🎬 В какой формат конвертировать видео? Пропорции сохранятся."
            ),
            reply_markup=conversion_formats_keyboard(
                payload.artifact_id,
                audio=audio,
            ),
        )
        return
    if payload.action in COVER_MEDIA_ACTIONS:
        if cover_sessions is None:
            raise ValidationError("media cover dialog is unavailable")
        if not isinstance(callback.message, Message):
            raise ValidationError("media action message is unavailable")
        cover_sessions.begin(
            user_id,
            chat_id,
            action=payload.action,
            artifact_id=payload.artifact_id,
        )
        await callback.answer("Жду картинку 🖼")
        await callback.message.answer(
            "🖼 Пришлите обложку как фото или файл JPEG, PNG или WebP.\n"
            "Я встрою её в метаданные и отправлю готовый файл 💜",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")]
                ]
            ),
        )
        return
    if payload.action in TRIM_MEDIA_ACTIONS:
        if trim_sessions is None:
            raise ValidationError("media trim dialog is unavailable")
        if not isinstance(callback.message, Message):
            raise ValidationError("media action message is unavailable")
        trim_sessions.begin(
            user_id,
            chat_id,
            action=payload.action,
            artifact_id=payload.artifact_id,
            source_message_id=callback.message.message_id,
        )
        kind = "видео" if payload.action is MediaAction.VIDEO_TRIM else "аудио"
        await callback.answer("Укажите начало фрагмента ✂️")
        await callback.message.edit_text(
            f"✂️ Обрезаю {kind}. Напишите, с какого момента начать.\n"
            "Например: 75, 1:15 или 01:02:03 💜",
            reply_markup=trim_cancel_keyboard(),
        )
        return
    await callback.answer("Я начала обработку ✨")
    progress: ProgressCallback | None = None
    progress_message = None
    if isinstance(callback.message, Message):
        progress_message = await callback.message.answer("✨ Я начала обработку: 0%")
        progress = TelegramProgressReporter(progress_message.edit_text).report
    result = await actions.execute(
        payload.action,
        payload.artifact_id,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{callback.id}:{payload.action.value}",
        progress=progress,
    )
    if progress_message is not None:
        if result.queued:
            text = accepted_message(duplicate=result.duplicate)
        else:
            text = (
                "🌷 Этот результат уже был подготовлен — я отправила его ещё раз 💜"
                if result.duplicate
                else "✅ Готово! Я отправила результат выше 💜"
            )
        await progress_message.edit_text(text)


async def handle_media_download(
    message: Message,
    module: str,
) -> None:
    text = message.text or ""
    _, separator, url = text.partition(" ")
    if not separator or not url.strip():
        command = "vdownload" if module == "video" else "adownload"
        raise ValidationError(f"Укажите ссылку: /{command} https://example.com/media")
    prompt = (
        "🎬 Выберите качество видео — я скачаю его не выше указанного разрешения:"
        if module == "video"
        else "🎧 В каком качестве подготовить MP3?"
    )
    keyboard = (
        video_quality_keyboard()
        if module == "video"
        else audio_quality_keyboard(playlist_available=contains_playlist_reference(url.strip()))
    )
    await message.reply(
        prompt,
        reply_markup=keyboard,
    )


async def handle_media_download_url(
    message: Message,
    downloads: MediaDownloadGateway,
    module: str,
    url: str,
    user_id: UserId,
    chat_id: ChatId,
    *,
    source_message_id: int,
    video_height: int | None = None,
    audio_bitrate_kbps: int | None = None,
    time_range: TimeRange | None = None,
) -> None:
    if module == "video" and video_height is None:
        video_height = 720
    if module == "audio" and audio_bitrate_kbps is None:
        audio_bitrate_kbps = 192
    quality = video_height if module == "video" else audio_bitrate_kbps
    kind = "видео" if module == "video" else "аудио"
    start_text = (
        f"✂️ Я загружаю и обрезаю {kind}…" if time_range is not None else "⏳ Я начинаю загрузку…"
    )
    progress_message = await message.answer(start_text)
    progress = TelegramProgressReporter(progress_message.edit_text)
    result = await downloads.execute(
        module,
        url,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=(
            f"telegram:{chat_id}:{source_message_id}:{module}.download:{quality}"
            + ("" if time_range is None else f":trim:{time_range.start_ms}:{time_range.end_ms}")
        ),
        video_height=video_height,
        audio_bitrate_kbps=audio_bitrate_kbps,
        time_range=time_range,
        progress=progress.report,
    )
    if result.queued:
        text = accepted_message(duplicate=result.duplicate)
    else:
        text = (
            "🌷 Этот файл уже был готов — я отправила его ещё раз 💜"
            if result.duplicate
            else "✅ Готово! Я отправила файл выше 💜"
        )
    await progress_message.edit_text(text)


async def handle_multi_media_action(
    message: Message,
    actions: MediaActionGateway,
    action: MediaAction,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split()
    minimum = 2 if action is MediaAction.PDF_MERGE else 1
    if len(parts) < minimum + 1:
        command = "pdfmerge" if action is MediaAction.PDF_MERGE else "imagespdf"
        raise ValidationError(
            f"📎 Сначала отправьте нужные файлы, затем выберите действие «/{command}»."
        )
    try:
        artifact_ids = tuple(ArtifactId.parse(value) for value in parts[1:])
    except ValueError as error:
        raise ValidationError(
            "🌷 Не удалось выбрать файлы. Отправьте их ещё раз, пожалуйста."
        ) from error
    result = await actions.execute_many(
        action,
        artifact_ids,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:{action.value}",
    )
    await message.answer(accepted_message(duplicate=result.duplicate))


def build_media_router(
    module: str,
    shell: TelegramShell,
    actions: MediaActionGateway,
    presenter: RussianPresenter,
    *,
    trim_sessions: MediaTrimSessions | None = None,
    cover_sessions: MediaCoverSessions | None = None,
) -> Router:
    if module not in {"video", "audio", "image", "document"}:
        raise ValueError("media router module must be video, audio, image or document")
    router = Router(name=module)

    async def menu(message: Message) -> None:
        enabled = await shell.enabled_capabilities()
        labels = [_LABELS[item] for item in enabled if item.startswith(f"{module}.")]
        title = {
            "video": "Видео",
            "audio": "Аудио",
            "image": "Изображения",
            "document": "Документы",
        }[module]
        await message.answer(
            f"{title} ✨\nЯ умею: "
            + ", ".join(labels)
            + ".\n\nПришлите файл — я покажу удобные кнопки 💜"
        )

    async def action_callback(
        callback: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_media_callback(
            callback,
            actions,
            user_id,
            chat_id,
            trim_sessions,
            cover_sessions,
        )

    async def download(message: Message) -> None:
        await handle_media_download(message, module)

    async def multi_action(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        action = MediaAction.PDF_MERGE if module == "document" else MediaAction.IMAGE_TO_PDF
        await handle_multi_media_action(message, actions, action, user_id, chat_id)

    router.message.register(menu, Command(module))
    if module in {"video", "audio"}:
        router.message.register(
            download,
            Command("vdownload" if module == "video" else "adownload"),
        )
    elif module in {"document", "image"}:
        router.message.register(
            multi_action,
            Command("pdfmerge" if module == "document" else "imagespdf"),
        )
    router.callback_query.register(action_callback, F.data.startswith("m:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
