# ruff: noqa: RUF001
"""Telegram commands for durable Advanced AI workflows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, UserId
from diva.intelligence.durable_advanced import AdvancedGateway, AdvancedTask
from diva.interfaces.telegram.callback_codec import decode_advanced_callback
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter

_COMMANDS = {
    "ocr": (AdvancedTask.OCR, 1, False),
    "docunderstand": (AdvancedTask.UNDERSTAND, 1, False),
    "doccompare": (AdvancedTask.COMPARE, 2, False),
    "docextract": (AdvancedTask.EXTRACT, 1, True),
    "aiupscale": (AdvancedTask.UPSCALE, 1, False),
    "aibackground": (AdvancedTask.REMOVE_BACKGROUND, 1, False),
    "aistyle": (AdvancedTask.STYLE, 1, True),
    "aigenerate": (AdvancedTask.GENERATE, 0, True),
}


async def handle_advanced(
    message: Message,
    advanced: AdvancedGateway,
    user_id: UserId,
    chat_id: ChatId,
    command: str,
) -> None:
    try:
        task, artifact_count, argument_required = _COMMANDS[command]
    except KeyError as error:
        raise ValidationError("Неизвестная Advanced AI команда") from error
    parts = (message.text or "").split(maxsplit=artifact_count + 1)
    minimum = 1 + artifact_count + int(argument_required)
    if len(parts) < minimum:
        raise ValidationError(_usage(command))
    try:
        artifact_ids = tuple(
            ArtifactId.parse(parts[index]) for index in range(1, artifact_count + 1)
        )
    except (IndexError, ValueError) as error:
        raise ValidationError(_usage(command)) from error
    argument = parts[artifact_count + 1].strip() if len(parts) > artifact_count + 1 else ""
    result = await advanced.enqueue(
        task,
        artifact_ids,
        argument,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:advanced.{task.value}",
    )
    status = "уже в очереди" if result.duplicate else "поставлена в очередь"
    await message.answer(
        f"✨ Я приняла AI-задачу: {status}.\n"
        f"Когда закончу, сразу пришлю результат 💜\nID операции: {result.operation_id}"
    )


async def handle_advanced_callback(
    callback: CallbackQuery,
    advanced: AdvancedGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("AI callback has no data")
    payload = decode_advanced_callback(callback.data)
    if payload.task not in {
        AdvancedTask.OCR,
        AdvancedTask.UNDERSTAND,
        AdvancedTask.UPSCALE,
        AdvancedTask.REMOVE_BACKGROUND,
        AdvancedTask.STYLE,
    }:
        raise ValidationError("Эта AI-функция требует дополнительного описания")
    argument = (
        "Создай выразительную художественную версию, сохрани главный объект и композицию"
        if payload.task is AdvancedTask.STYLE
        else ""
    )
    result = await advanced.enqueue(
        payload.task,
        (payload.artifact_id,),
        argument,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{callback.id}:advanced.{payload.task.value}",
    )
    await callback.answer("Я приняла AI-задачу ✨")
    if isinstance(callback.message, Message):
        status = "уже выполняется" if result.duplicate else "принята"
        await callback.message.answer(
            f"✨ AI-задача {status}. Я всё обработаю и отправлю результат сюда 💜\n"
            f"ID: {result.operation_id}"
        )


def build_advanced_router(
    advanced: AdvancedGateway,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="advanced")

    def handler(
        command: str,
    ) -> Callable[[Message, UserId, ChatId], Awaitable[None]]:
        async def execute(message: Message, user_id: UserId, chat_id: ChatId) -> None:
            await handle_advanced(message, advanced, user_id, chat_id, command)

        return execute

    async def callback(
        query: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_advanced_callback(query, advanced, user_id, chat_id)

    for command in _COMMANDS:
        router.message.register(handler(command), Command(command))
    router.callback_query.register(callback, F.data.startswith("a:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router


def _usage(command: str) -> str:
    return {
        "ocr": "Используйте: /ocr <artifact_id>",
        "docunderstand": "Используйте: /docunderstand <artifact_id>",
        "doccompare": "Используйте: /doccompare <artifact_id_1> <artifact_id_2>",
        "docextract": "Используйте: /docextract <artifact_id> поле1,поле2",
        "aiupscale": "Используйте: /aiupscale <artifact_id>",
        "aibackground": "Используйте: /aibackground <artifact_id>",
        "aistyle": "Используйте: /aistyle <artifact_id> <описание стиля>",
        "aigenerate": "Используйте: /aigenerate <описание изображения>",
    }[command]
