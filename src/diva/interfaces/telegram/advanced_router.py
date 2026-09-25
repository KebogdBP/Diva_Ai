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
from diva.interfaces.telegram.conversation_sessions import (
    AIConversationSessions,
    ConversationKind,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter, accepted_message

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
_COMMENTS_CANCEL_CALLBACK = "a:comments:cancel"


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


class PendingCommentsQuestionFilter(BaseFilter):
    def __init__(self, sessions: AIConversationSessions) -> None:
        self._sessions = sessions

    async def __call__(self, message: Message, user_id: UserId, chat_id: ChatId) -> bool:
        text = (message.text or "").strip()
        return (
            bool(text)
            and not text.startswith("/")
            and not text.startswith(("http://", "https://"))
            and self._sessions.get(user_id, chat_id, ConversationKind.COMMENTS) is not None
        )


def image_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data=_GENERATE_CANCEL_CALLBACK)]
        ]
    )


def comments_conversation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Завершить разговор",
                    callback_data=_COMMENTS_CANCEL_CALLBACK,
                )
            ]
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
    await message.answer(accepted_message(duplicate=result.duplicate))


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
    await message.answer(
        "🎨 Спасибо, описание получила!\n" + accepted_message(duplicate=result.duplicate)
    )


async def handle_advanced_callback(
    callback: CallbackQuery,
    advanced: AdvancedGateway,
    user_id: UserId,
    chat_id: ChatId,
    prompt_sessions: ImagePromptSessions | None = None,
    conversation_sessions: AIConversationSessions | None = None,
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
    if callback.data == _COMMENTS_CANCEL_CALLBACK:
        if conversation_sessions is not None:
            conversation_sessions.clear(user_id, chat_id)
        await callback.answer("Диалог завершён")
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "✅ Я завершила разговор о комментариях. Чтобы вернуться к нему, снова "
                "нажмите «Задать свой вопрос» 💜"
            )
        return
    payload = decode_advanced_callback(callback.data)
    if payload.task is AdvancedTask.COMMENTS_ANSWER:
        if conversation_sessions is None:
            raise ValidationError("Режим вопросов сейчас недоступен")
        conversation_sessions.begin(
            user_id,
            chat_id,
            ConversationKind.COMMENTS,
            payload.artifact_id.value,
        )
        await callback.answer("Можно спрашивать ✨")
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "❓ Напишите любой вопрос об этих комментариях обычным сообщением.\n\n"
                "Например: «Что людям понравилось больше всего?» или «Какие проблемы "
                "упоминают чаще?». Я сохраняю контекст 15 минут 💜",
                reply_markup=comments_conversation_keyboard(),
            )
        return
    if payload.task not in {
        AdvancedTask.OCR,
        AdvancedTask.UNDERSTAND,
        AdvancedTask.UPSCALE,
        AdvancedTask.REMOVE_BACKGROUND,
        AdvancedTask.STYLE,
        AdvancedTask.COMMENTS_ANALYZE,
        AdvancedTask.COMMENTS_SUMMARIZE,
        AdvancedTask.COMMENTS_POPULAR,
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
        await callback.message.answer(accepted_message(duplicate=result.duplicate))


async def handle_pending_comments_question(
    message: Message,
    advanced: AdvancedGateway,
    sessions: AIConversationSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    context = sessions.get(user_id, chat_id, ConversationKind.COMMENTS)
    if context is None:
        raise ValidationError("Я больше не сохраняю контекст этих комментариев")
    question = (message.text or "").strip()
    if not question:
        raise ValidationError("Вопрос не может быть пустым")
    result = await advanced.enqueue(
        AdvancedTask.COMMENTS_ANSWER,
        (ArtifactId(context.subject_id),),
        question,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:advanced.comments_answer",
    )
    sessions.refresh(user_id, chat_id)
    await message.answer(
        "💭 Я изучаю мнения и готовлю ответ…\n" + accepted_message(duplicate=result.duplicate)
    )


def build_advanced_router(
    advanced: AdvancedGateway,
    presenter: RussianPresenter,
    conversation_sessions: AIConversationSessions | None = None,
) -> Router:
    router = Router(name="advanced")
    prompt_sessions = ImagePromptSessions()
    conversation_sessions = conversation_sessions or AIConversationSessions()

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
            conversation_sessions,
        )

    async def pending_prompt(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_pending_image_prompt(
            message,
            advanced,
            prompt_sessions,
            user_id,
            chat_id,
        )

    async def pending_comments_question(
        message: Message,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_pending_comments_question(
            message,
            advanced,
            conversation_sessions,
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
    router.message.register(
        pending_comments_question,
        F.text,
        PendingCommentsQuestionFilter(conversation_sessions),
    )
    router.callback_query.register(callback, F.data.startswith("a:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router


def _usage(command: str) -> str:
    return {
        "ocr": "📎 Сначала отправьте файл, затем нажмите «Распознать текст (OCR)».",
        "docunderstand": "📎 Сначала отправьте документ, затем выберите «Понять документ».",
        "doccompare": "📎 Отправьте документы, которые хотите сравнить, пожалуйста.",
        "docextract": "📎 Сначала отправьте документ — я покажу доступные действия.",
        "aiupscale": "🖼 Сначала отправьте изображение, затем нажмите «Улучшить качество AI».",
        "aibackground": "🖼 Сначала отправьте изображение, затем нажмите «Удалить фон AI».",
        "aistyle": "🖼 Сначала отправьте изображение, затем нажмите «Стилизовать AI».",
        "aigenerate": "🎨 Отправьте /aigenerate, а затем опишите желаемое изображение.",
    }[command]
