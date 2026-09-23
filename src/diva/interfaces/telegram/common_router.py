"""Thin Telegram handlers for commands shared by every capability."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from diva.application.session_service import TelegramShell
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.callback_codec import CallbackAction, decode_callback
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


async def handle_start(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    await shell.start(user_id, chat_id)
    await message.answer(presenter.start())


async def handle_help(
    message: Message,
    shell: TelegramShell,
    presenter: RussianPresenter,
) -> None:
    capabilities = await shell.enabled_capabilities()
    await message.answer(presenter.help(capabilities))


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


def build_common_router(shell: TelegramShell, presenter: RussianPresenter) -> Router:
    router = Router(name="common")

    async def start(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_start(message, shell, presenter, user_id, chat_id)

    async def help_command(message: Message) -> None:
        await handle_help(message, shell, presenter)

    async def status(message: Message, user_id: UserId) -> None:
        await handle_status(message, shell, presenter, user_id)

    async def cancel(message: Message, user_id: UserId) -> None:
        await handle_cancel(message, shell, presenter, user_id)

    async def operation_callback(callback: CallbackQuery, user_id: UserId) -> None:
        await handle_operation_callback(callback, shell, presenter, user_id)

    router.message.register(start, CommandStart())
    router.message.register(help_command, Command("help"))
    router.message.register(status, Command("status"))
    router.message.register(cancel, Command("cancel"))
    router.callback_query.register(operation_callback, F.data.startswith("d:"))

    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
