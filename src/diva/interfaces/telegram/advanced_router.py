# ruff: noqa: RUF001
"""Telegram commands for durable Advanced AI workflows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, UserId
from diva.intelligence.durable_advanced import AdvancedGateway, AdvancedTask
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
    await message.answer(f"Advanced AI задача {status}. ID операции: {result.operation_id}")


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

    for command in _COMMANDS:
        router.message.register(handler(command), Command(command))
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.message.outer_middleware(CorrelationMiddleware())
    router.message.outer_middleware(UserContextMiddleware())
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
