# ruff: noqa: RUF001
"""Telegram commands for durable Advanced AI workflows."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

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
_GENERATE_CANCEL_CALLBACK = "a:generate:cancel"


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


@dataclass(frozen=True, slots=True)
class PendingImagePrompt:
    expires_at: float


class ImagePromptSessions:
    """Short-lived state for the friendly two-step image generation flow."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 15 * 60,
        max_sessions: int = 1_000,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_sessions <= 0:
            raise ValueError("image prompt session limits must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], PendingImagePrompt] = {}

    def begin(self, user_id: UserId, chat_id: ChatId) -> None:
        self._purge_expired()
        if len(self._items) >= self._max_sessions:
            oldest = min(self._items, key=lambda key: self._items[key].expires_at)
            self._items.pop(oldest)
        self._items[(user_id.value, chat_id.value)] = PendingImagePrompt(
            self._monotonic() + self._ttl_seconds
        )

    def pending(self, user_id: UserId, chat_id: ChatId) -> bool:
        self._purge_expired()
        return (user_id.value, chat_id.value) in self._items

    def pop(self, user_id: UserId, chat_id: ChatId) -> bool:
        self._purge_expired()
        return self._items.pop((user_id.value, chat_id.value), None) is not None

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        self._items.pop((user_id.value, chat_id.value), None)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            self._items.pop(key)


class PendingImagePromptFilter(BaseFilter):
    def __init__(self, sessions: ImagePromptSessions) -> None:
        self._sessions = sessions

    async def __call__(self, message: Message, user_id: UserId, chat_id: ChatId) -> bool:
        text = (message.text or "").strip()
        return bool(text) and not text.startswith("/") and self._sessions.pending(user_id, chat_id)


def image_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data=_GENERATE_CANCEL_CALLBACK)]
        ]
    )


async def handle_advanced(
    message: Message,
    advanced: AdvancedGateway,
    user_id: UserId,
    chat_id: ChatId,
    command: str,
    prompt_sessions: ImagePromptSessions | None = None,
) -> None:
    try:
        task, artifact_count, argument_required = _COMMANDS[command]
    except KeyError as error:
        raise ValidationError("Неизвестная Advanced AI команда") from error
    parts = (message.text or "").split(maxsplit=artifact_count + 1)
    if command == "aigenerate" and len(parts) == 1 and prompt_sessions is not None:
        prompt_sessions.begin(user_id, chat_id)
        await message.answer(
            "✨ Давайте создадим изображение! Опишите его следующим сообщением.\n\n"
            "Например: «Уютный домик у озера на закате, акварель» 🎨",
            reply_markup=image_prompt_keyboard(),
        )
        return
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


async def handle_pending_image_prompt(
    message: Message,
    advanced: AdvancedGateway,
    sessions: ImagePromptSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if not sessions.pop(user_id, chat_id):
        raise ValidationError("Я больше не жду описание изображения")
    prompt = (message.text or "").strip()
    if not prompt:
        raise ValidationError("Описание изображения не может быть пустым")
    result = await advanced.enqueue(
        AdvancedTask.GENERATE,
        (),
        prompt,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:advanced.generate",
    )
    status = "уже в очереди" if result.duplicate else "поставлена в очередь"
    await message.answer(
        f"🎨 Я приняла ваше описание — изображение {status}.\n"
        f"Когда закончу, сразу пришлю результат 💜\nID операции: {result.operation_id}"
    )


async def handle_advanced_callback(
    callback: CallbackQuery,
    advanced: AdvancedGateway,
    user_id: UserId,
    chat_id: ChatId,
    prompt_sessions: ImagePromptSessions | None = None,
) -> None:
    if callback.data is None:
        raise ValidationError("AI callback has no data")
    if callback.data == _GENERATE_CANCEL_CALLBACK:
        if prompt_sessions is not None:
            prompt_sessions.clear(user_id, chat_id)
        await callback.answer("Я отменила создание изображения")
        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                "❌ Хорошо, я отменила создание изображения. Когда захотите — снова нажмите "
                "/aigenerate 💜"
            )
        return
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
    prompt_sessions = ImagePromptSessions()

    def handler(
        command: str,
    ) -> Callable[[Message, UserId, ChatId], Awaitable[None]]:
        async def execute(message: Message, user_id: UserId, chat_id: ChatId) -> None:
            await handle_advanced(
                message,
                advanced,
                user_id,
                chat_id,
                command,
                prompt_sessions,
            )

        return execute

    async def callback(
        query: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_advanced_callback(
            query,
            advanced,
            user_id,
            chat_id,
            prompt_sessions,
        )

    async def pending_prompt(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_pending_image_prompt(
            message,
            advanced,
            prompt_sessions,
            user_id,
            chat_id,
        )

    for command in _COMMANDS:
        router.message.register(handler(command), Command(command))
    router.message.register(
        pending_prompt,
        F.text,
        PendingImagePromptFilter(prompt_sessions),
    )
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
