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
    if callback.data not in {"l:v", "l:a", "l:c"}:
        raise ValidationError("unknown link action")
    if not isinstance(callback.message, Message):
        raise ValidationError("link action message is unavailable")
    if callback.data == "l:c":
        await callback.answer("Отменено")
        await callback.message.edit_text("❌ Действие отменено.")
        return
    original = callback.message.reply_to_message
    url = extract_first_url(None if original is None else (original.text or original.caption))
    if url is None or original is None:
        raise ValidationError("source link is unavailable")
    module = "video" if callback.data == "l:v" else "audio"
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
