# ruff: noqa: RUF001
"""Friendly catch-all Telegram input flow for links and unknown text."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ForceReply, Message

from diva.application.media_actions import MediaAction, MediaActionGateway, MediaDownloadGateway
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, OperationId, UserId
from diva.core.media import TimeRange
from diva.intelligence.durable_url import UrlContentAction, UrlContentGateway
from diva.interfaces.telegram.common_router import main_menu_keyboard
from diva.interfaces.telegram.download_menus import (
    audio_delivery_keyboard,
    audio_quality_keyboard,
    contains_playlist_reference,
    link_actions_keyboard,
    trim_cancel_keyboard,
    video_delivery_keyboard,
    video_quality_keyboard,
)
from diva.interfaces.telegram.media_router import (
    MediaCoverSessions,
    MediaTrimSessions,
    handle_media_download_url,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter, accepted_message

_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_VIDEO_HEIGHTS = frozenset({480, 720, 1080})
_AUDIO_BITRATES = frozenset({128, 192, 320})
_MAX_TRIM_DURATION_MS = 2 * 60 * 60 * 1000


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


@dataclass(slots=True)
class PendingUrlTrim:
    url: str
    module: str
    quality: int
    source_message_id: int
    expires_at: float
    start_ms: int | None = None


class UrlTrimSessions:
    """Short-lived, bounded trim state for URL video and audio downloads."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 30 * 60,
        max_sessions: int = 1_000,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_sessions <= 0:
            raise ValueError("URL trim session limits must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], PendingUrlTrim] = {}

    def begin(
        self,
        user_id: UserId,
        chat_id: ChatId,
        *,
        url: str,
        module: str,
        quality: int,
        source_message_id: int,
    ) -> None:
        if module not in {"video", "audio"}:
            raise ValueError("URL trim module must be video or audio")
        self._purge_expired()
        if len(self._items) >= self._max_sessions:
            oldest = min(self._items, key=lambda key: self._items[key].expires_at)
            self._items.pop(oldest)
        self._items[(user_id.value, chat_id.value)] = PendingUrlTrim(
            url,
            module,
            quality,
            source_message_id,
            self._monotonic() + self._ttl_seconds,
        )

    def get(self, user_id: UserId, chat_id: ChatId) -> PendingUrlTrim | None:
        self._purge_expired()
        return self._items.get((user_id.value, chat_id.value))

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        self._items.pop((user_id.value, chat_id.value), None)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            self._items.pop(key)


def extract_first_url(text: str | None) -> str | None:
    match = _URL.search(text or "")
    if match is None:
        return None
    url = match.group(0).rstrip(".,;:!?)]}")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return url


async def handle_friendly_text(
    message: Message,
    presenter: RussianPresenter,
) -> None:
    url = extract_first_url(message.text)
    if url is None:
        await message.answer(presenter.unknown_input(), reply_markup=main_menu_keyboard())
        return
    await message.reply(presenter.link_prompt(), reply_markup=link_actions_keyboard())


async def handle_link_command(
    message: Message,
    presenter: RussianPresenter,
) -> None:
    if extract_first_url(message.text) is not None:
        await handle_friendly_text(message, presenter)
        return
    await message.reply(
        "🔗 Пришлите ссылку следующим сообщением — я сразу покажу доступные действия 💜",
        reply_markup=ForceReply(
            selective=True,
            input_field_placeholder="Вставьте ссылку для Diva",
        ),
    )


async def handle_link_callback(
    callback: CallbackQuery,
    downloads: MediaDownloadGateway,
    user_id: UserId,
    chat_id: ChatId,
    trim_sessions: UrlTrimSessions,
    url_content: UrlContentGateway | None = None,
    media_trim_sessions: MediaTrimSessions | None = None,
    media_cover_sessions: MediaCoverSessions | None = None,
) -> None:
    if callback.data is not None and callback.data.startswith("l:r:"):
        if not isinstance(callback.message, Message):
            raise ValidationError("link action message is unavailable")
        operation_id = OperationId.parse(callback.data.removeprefix("l:r:"))
        url = await downloads.source_url(operation_id, owner_user_id=user_id)
        if url is None:
            raise ValidationError("source link is unavailable")
        await callback.answer("Возвращаюсь к ссылке ✨")
        await callback.message.edit_text(f"🔗 Исходная ссылка:\n{url}")
        await callback.message.reply(
            "💜 Я вернулась к этому материалу. Что хотите сделать?",
            reply_markup=link_actions_keyboard(),
        )
        return
    allowed = {
        "l:v",
        "l:a",
        "l:ap",
        "l:v:480",
        "l:v:720",
        "l:v:1080",
        "l:v:480:f",
        "l:v:720:f",
        "l:v:1080:f",
        "l:v:480:t",
        "l:v:720:t",
        "l:v:1080:t",
        "l:a:128",
        "l:a:192",
        "l:a:320",
        "l:a:128:f",
        "l:a:192:f",
        "l:a:320:f",
        "l:a:128:t",
        "l:a:192:t",
        "l:a:320:t",
        "l:s",
        "l:m",
        "l:b",
        "l:c",
    }
    if callback.data not in allowed:
        raise ValidationError("unknown link action")
    if not isinstance(callback.message, Message):
        raise ValidationError("link action message is unavailable")
    if callback.data == "l:c":
        trim_sessions.clear(user_id, chat_id)
        if media_trim_sessions is not None:
            media_trim_sessions.clear(user_id, chat_id)
        if media_cover_sessions is not None:
            media_cover_sessions.clear(user_id, chat_id)
        await callback.answer("Я всё отменила")
        await callback.message.edit_text(
            "❌ Я отменила действие. Можно выбрать что-нибудь другое 💜"
        )
        return
    if callback.data == "l:v":
        await callback.answer()
        await callback.message.edit_text(
            "🎬 Выберите качество видео — я скачаю его не выше указанного разрешения:",
            reply_markup=video_quality_keyboard(),
        )
        return
    if callback.data == "l:a":
        original = callback.message.reply_to_message
        source_url = extract_first_url(
            None if original is None else (original.text or original.caption)
        )
        await callback.answer()
        await callback.message.edit_text(
            "🎧 В каком качестве подготовить MP3?",
            reply_markup=audio_quality_keyboard(
                playlist_available=(
                    source_url is not None and contains_playlist_reference(source_url)
                )
            ),
        )
        return
    if callback.data == "l:b":
        trim_sessions.clear(user_id, chat_id)
        await callback.answer()
        await callback.message.edit_text(
            "🔗 Я вернулась к выбору. Что подготовить для вас?",
            reply_markup=link_actions_keyboard(),
        )
        return
    original = callback.message.reply_to_message
    url = extract_first_url(None if original is None else (original.text or original.caption))
    if url is None or original is None:
        raise ValidationError("source link is unavailable")
    if callback.data in {"l:s", "l:m"}:
        if url_content is None:
            raise ValidationError("обработка текста по ссылке пока недоступна")
        action = (
            UrlContentAction.TRANSCRIPT if callback.data == "l:s" else UrlContentAction.COMMENTS
        )
        result = await url_content.execute(
            action,
            url,
            owner_user_id=user_id,
            chat_id=chat_id.value,
            idempotency_key=(f"telegram:{chat_id}:{original.message_id}:source:{action.value}"),
        )
        await callback.answer("Я приняла задачу ✨")
        text = (
            "📝 Сначала проверю готовые субтитры. Если их нет, аккуратно распознаю "
            "аудиодорожку. Результат пришлю сюда 💜"
            if action is UrlContentAction.TRANSCRIPT
            else ("💬 Собираю доступные публичные комментарии. Скоро пришлю их отдельным файлом 💜")
        )
        await callback.message.edit_text(
            accepted_message(duplicate=True) if result.duplicate else text
        )
        return
    if callback.data == "l:ap":
        await callback.answer("Я загружаю весь плейлист ✨")
        await callback.message.edit_reply_markup(reply_markup=None)
        await handle_media_download_url(
            callback.message,
            downloads,
            "audio_playlist",
            url,
            user_id,
            chat_id,
            source_message_id=original.message_id,
            audio_bitrate_kbps=192,
        )
        return
    parts = callback.data.split(":")
    _, module_code, raw_quality = parts[:3]
    module = "video" if module_code == "v" else "audio"
    quality = int(raw_quality)
    if len(parts) == 3:
        if module == "video" and quality not in _VIDEO_HEIGHTS:
            raise ValidationError("unknown video quality")
        if module == "audio" and quality not in _AUDIO_BITRATES:
            raise ValidationError("unknown audio quality")
        await callback.answer()
        if module == "video":
            text = f"🎬 Отлично, {quality}p! Скачать видео целиком или вырезать фрагмент?"
            keyboard = video_delivery_keyboard(quality)
        else:
            text = f"🎧 Отлично, MP3 {quality} кбит/с! Скачать аудио целиком или вырезать фрагмент?"
            keyboard = audio_delivery_keyboard(quality)
        await callback.message.edit_text(text, reply_markup=keyboard)
        return
    if parts[3] == "t":
        trim_sessions.begin(
            user_id,
            chat_id,
            url=url,
            module=module,
            quality=quality,
            source_message_id=original.message_id,
        )
        await callback.answer()
        kind = "видео" if module == "video" else "аудио"
        await callback.message.edit_text(
            f"✂️ Обрезаю {kind}. Напишите, с какого момента начать фрагмент.\n"
            "Например: 75, 1:15 или 01:02:03 💜",
            reply_markup=trim_cancel_keyboard(),
        )
        return
    await callback.answer("Я начинаю загрузку ✨")
    await callback.message.edit_reply_markup(reply_markup=None)
    await handle_media_download_url(
        callback.message,
        downloads,
        module,
        url,
        user_id,
        chat_id,
        source_message_id=original.message_id,
        video_height=quality if module == "video" else None,
        audio_bitrate_kbps=quality if module == "audio" else None,
    )


def parse_time_input(value: str) -> int:
    """Parse seconds, MM:SS or HH:MM:SS into milliseconds."""

    value = value.strip()
    if not value:
        raise ValidationError("Время не может быть пустым.")
    if value.isdigit():
        return int(value) * 1000
    parts = value.split(":")
    if len(parts) not in {2, 3} or not all(part.isdigit() for part in parts):
        raise ValidationError("Используйте формат 125, 2:05 или 1:30:45.")
    numbers = [int(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        if seconds >= 60:
            raise ValidationError("Секунды должны быть меньше 60.")
        return (minutes * 60 + seconds) * 1000
    hours, minutes, seconds = numbers
    if minutes >= 60 or seconds >= 60:
        raise ValidationError("Минуты и секунды должны быть меньше 60.")
    return (hours * 3600 + minutes * 60 + seconds) * 1000


async def handle_trim_time(
    message: Message,
    downloads: MediaDownloadGateway,
    trim_sessions: UrlTrimSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> bool:
    state = trim_sessions.get(user_id, chat_id)
    if state is None:
        return False
    try:
        value_ms = parse_time_input(message.text or "")
    except ValidationError as error:
        await message.answer(str(error), reply_markup=trim_cancel_keyboard())
        return True
    if state.start_ms is None:
        state.start_ms = value_ms
        await message.answer(
            "✨ Начало запомнила. Теперь напишите конечное время, например 1:25.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    if value_ms <= state.start_ms:
        await message.answer(
            "🌷 Конечное время должно быть позже начального. Попробуйте ещё раз.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    time_range = TimeRange(state.start_ms, value_ms)
    if time_range.duration_ms > _MAX_TRIM_DURATION_MS:
        await message.answer(
            "⏱ Я могу подготовить фрагмент длиной до 2 часов. Укажите другое конечное время.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    trim_sessions.clear(user_id, chat_id)
    await handle_media_download_url(
        message,
        downloads,
        state.module,
        state.url,
        user_id,
        chat_id,
        source_message_id=state.source_message_id,
        video_height=state.quality if state.module == "video" else None,
        audio_bitrate_kbps=state.quality if state.module == "audio" else None,
        time_range=time_range,
    )
    return True


async def handle_media_trim_time(
    message: Message,
    actions: MediaActionGateway,
    trim_sessions: MediaTrimSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> bool:
    """Collect an exact uploaded-media range and enqueue the durable trim."""

    state = trim_sessions.get(user_id, chat_id)
    if state is None:
        return False
    try:
        value_ms = parse_time_input(message.text or "")
    except ValidationError as error:
        await message.answer(str(error), reply_markup=trim_cancel_keyboard())
        return True
    if state.start_ms is None:
        state.start_ms = value_ms
        await message.answer(
            "✨ Начало запомнила. Теперь напишите конечное время, например 1:25.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    if value_ms <= state.start_ms:
        await message.answer(
            "🌷 Конечное время должно быть позже начального. Попробуйте ещё раз.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    time_range = TimeRange(state.start_ms, value_ms)
    if time_range.duration_ms > _MAX_TRIM_DURATION_MS:
        await message.answer(
            "⏱ Я могу подготовить фрагмент длиной до 2 часов. Укажите другое конечное время.",
            reply_markup=trim_cancel_keyboard(),
        )
        return True
    trim_sessions.clear(user_id, chat_id)
    result = await actions.execute(
        state.action,
        state.artifact_id,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=(
            f"telegram:{chat_id}:{state.source_message_id}:{state.action.value}"
            f":trim:{time_range.start_ms}:{time_range.end_ms}"
        ),
        time_range=time_range,
    )
    kind = "видео" if state.action is MediaAction.VIDEO_TRIM else "аудио"
    await message.answer(
        accepted_message(duplicate=result.duplicate)
        if result.queued
        else f"✅ Готово! Я отправила обрезанное {kind} выше 💜"
    )
    return True


def build_input_router(
    downloads: MediaDownloadGateway,
    presenter: RussianPresenter,
    url_content: UrlContentGateway | None = None,
    *,
    actions: MediaActionGateway | None = None,
    media_trim_sessions: MediaTrimSessions | None = None,
    media_cover_sessions: MediaCoverSessions | None = None,
    trim_sessions: UrlTrimSessions | None = None,
) -> Router:
    router = Router(name="friendly_input")
    trim_sessions = trim_sessions or UrlTrimSessions()

    async def text(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        if (
            actions is not None
            and media_trim_sessions is not None
            and await handle_media_trim_time(
                message, actions, media_trim_sessions, user_id, chat_id
            )
        ):
            return
        if await handle_trim_time(message, downloads, trim_sessions, user_id, chat_id):
            return
        await handle_friendly_text(message, presenter)

    async def link_command(message: Message) -> None:
        await handle_link_command(message, presenter)

    async def link_action(callback: CallbackQuery, user_id: UserId, chat_id: ChatId) -> None:
        await handle_link_callback(
            callback,
            downloads,
            user_id,
            chat_id,
            trim_sessions,
            url_content,
            media_trim_sessions,
            media_cover_sessions,
        )

    router.message.register(link_command, Command("link"))
    router.message.register(text, F.text)
    router.callback_query.register(link_action, F.data.startswith("l:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
