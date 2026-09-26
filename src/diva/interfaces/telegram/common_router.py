"""Thin Telegram handlers for commands shared by every capability."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from diva.application.session_service import TelegramShell
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.callback_codec import CallbackAction, decode_callback
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.persona import send_persona_sticker
from diva.interfaces.telegram.presenters import RussianPresenter

MENU_LINK = "🔗 Скачать по ссылке"
MENU_CHAT = "💬 Поговорить с Diva"
MENU_FILE = "📎 Обработать файл"
MENU_STATUS = "📊 Статус"
MENU_HELP = "ℹ️ Помощь"


def main_menu_keyboard(*, chat_enabled: bool = False) -> ReplyKeyboardMarkup:
    first_row = [KeyboardButton(text=MENU_LINK), KeyboardButton(text=MENU_FILE)]
    rows = [[KeyboardButton(text=MENU_CHAT)], first_row] if chat_enabled else [first_row]
    return ReplyKeyboardMarkup(
        keyboard=[*rows, [KeyboardButton(text=MENU_STATUS), KeyboardButton(text=MENU_HELP)]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Напишите Diva или пришлите файл 💜",
    )


async def handle_start(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
    user_id: UserId,
    chat_id: ChatId,
    persona_sticker_id: str | None = None,
    *,
    chat_enabled: bool = False,
) -> None:
    await shell.start(user_id, chat_id)
    await send_persona_sticker(message, persona_sticker_id)
    await message.answer(
        presenter.start(chat_enabled=chat_enabled),
        reply_markup=main_menu_keyboard(chat_enabled=chat_enabled),
    )


async def handle_help(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
    *,
    chat_enabled: bool = False,
) -> None:
    capabilities = await shell.enabled_capabilities()
    await message.answer(
        presenter.help(capabilities, chat_enabled=chat_enabled),
        reply_markup=main_menu_keyboard(chat_enabled=chat_enabled),
    )


async def handle_status(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
    user_id: UserId,
) -> None:
    summary = await shell.status(user_id)
    await message.answer(presenter.status(summary))


async def handle_cancel(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
    user_id: UserId,
) -> None:
    outcome = await shell.cancel(user_id)
    await message.answer(presenter.cancel(outcome))


async def handle_operation_callback(
    callback: CallbackQuery,
    shell: TelegramShell,
    presenter: RussianPresenter,
    user_id: UserId,
) -> None:
    if callback.data is None:
        raise ValidationError("callback has no data")
    payload = decode_callback(callback.data)
    if payload.action is not CallbackAction.CANCEL:
        raise ValidationError("unsupported callback action")
    outcome = await shell.cancel(user_id, payload.operation_id)
    await callback.answer(presenter.cancel(outcome))


def build_common_router(
    shell: TelegramShell,
    presenter: RussianPresenter,
    *,
    persona_sticker_id: str | None = None,
    chat_enabled: bool = False,
) -> Router:
    router = Router(name="common")

    async def start(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_start(
            message,
            shell,
            presenter,
            user_id,
            chat_id,
            persona_sticker_id,
            chat_enabled=chat_enabled,
        )

    async def help_command(message: Message) -> None:
        await handle_help(message, shell, presenter, chat_enabled=chat_enabled)

    async def status(message: Message, user_id: UserId) -> None:
        await handle_status(message, shell, presenter, user_id)

    async def cancel(message: Message, user_id: UserId) -> None:
        await handle_cancel(message, shell, presenter, user_id)

    async def link_hint(message: Message) -> None:
        await message.answer(
            "🔗 Пришлите ссылку одним сообщением — я сразу покажу варианты кнопками 💜"
        )

    async def file_hint(message: Message) -> None:
        await message.answer(
            "📎 Нажмите скрепку рядом с полем ввода и отправьте видео, аудио, изображение "
            "или документ. Я приму файл и подскажу, что можно сделать ✨"
        )

    async def operation_callback(callback: CallbackQuery, user_id: UserId) -> None:
        await handle_operation_callback(callback, shell, presenter, user_id)

    router.message.register(start, CommandStart())
    router.message.register(help_command, Command("help"))
    router.message.register(status, Command("status"))
    router.message.register(cancel, Command("cancel"))
    router.message.register(link_hint, F.text == MENU_LINK)
    router.message.register(file_hint, F.text == MENU_FILE)
    router.message.register(status, F.text == MENU_STATUS)
    router.message.register(help_command, F.text == MENU_HELP)
    router.callback_query.register(operation_callback, F.data.startswith("d:"))

    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
