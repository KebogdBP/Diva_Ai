"""Friendly catch-all Telegram input flow for links and unknown text."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.application.media_actions import MediaDownloadGateway
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.common_router import main_menu_keyboard
from diva.interfaces.telegram.media_router import handle_media_download_url
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter

_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)


def link_actions_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 Скачать видео", callback_data="l:v"),
                InlineKeyboardButton(text="🎧 Скачать MP3", callback_data="l:a"),
            ],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def video_quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📱 480p", callback_data="l:v:480"),
                InlineKeyboardButton(text="📺 720p", callback_data="l:v:720"),
                InlineKeyboardButton(text="🖥 1080p", callback_data="l:v:1080"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:b")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def audio_quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎵 MP3 128", callback_data="l:a:128"),
                InlineKeyboardButton(text="🎵 MP3 192", callback_data="l:a:192"),
            ],
            [InlineKeyboardButton(text="💿 MP3 320", callback_data="l:a:320")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:b")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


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


async def handle_link_callback(
    callback: CallbackQuery,
    downloads: MediaDownloadGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    allowed = {
        "l:v",
        "l:a",
        "l:v:480",
        "l:v:720",
        "l:v:1080",
        "l:a:128",
        "l:a:192",
        "l:a:320",
        "l:b",
        "l:c",
    }
    if callback.data not in allowed:
        raise ValidationError("unknown link action")
    if not isinstance(callback.message, Message):
        raise ValidationError("link action message is unavailable")
    if callback.data == "l:c":
        await callback.answer("Отменено")
        await callback.message.edit_text("❌ Действие отменено.")
        return
    if callback.data == "l:v":
        await callback.answer()
        await callback.message.edit_text(
            "🎬 Выберите качество видео. Бот скачает не выше выбранного разрешения:",
            reply_markup=video_quality_keyboard(),
        )
        return
    if callback.data == "l:a":
        await callback.answer()
        await callback.message.edit_text(
            "🎧 Выберите качество MP3:",
            reply_markup=audio_quality_keyboard(),
        )
        return
    if callback.data == "l:b":
        await callback.answer()
        await callback.message.edit_text(
            "🔗 Ссылка получена. Что вы хотите получить?",
            reply_markup=link_actions_keyboard(),
        )
        return
    original = callback.message.reply_to_message
    url = extract_first_url(None if original is None else (original.text or original.caption))
    if url is None or original is None:
        raise ValidationError("source link is unavailable")
    _, module_code, raw_quality = callback.data.split(":")
    module = "video" if module_code == "v" else "audio"
    quality = int(raw_quality)
    await callback.answer("Начинаю загрузку")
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


def build_input_router(
    downloads: MediaDownloadGateway,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="friendly_input")

    async def text(message: Message) -> None:
        await handle_friendly_text(message, presenter)

    async def link_action(callback: CallbackQuery, user_id: UserId, chat_id: ChatId) -> None:
        await handle_link_callback(callback, downloads, user_id, chat_id)

    router.message.register(text, F.text)
    router.callback_query.register(link_action, F.data.startswith("l:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
