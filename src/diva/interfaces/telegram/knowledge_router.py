# ruff: noqa: RUF001
"""Telegram commands for summaries, chapters and grounded transcript questions."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, TranscriptId, UserId
from diva.intelligence.durable_knowledge import KnowledgeActionResult, KnowledgeGateway
from diva.intelligence.language import SummaryStyle
from diva.interfaces.telegram.callback_codec import (
    KnowledgeCallbackAction,
    decode_knowledge_callback,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


@dataclass(frozen=True, slots=True)
class PendingQuestion:
    transcript_id: TranscriptId
    expires_at: float


class KnowledgeQuestionSessions:
    def __init__(
        self,
        *,
        ttl_seconds: float = 15 * 60,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("question session TTL must be positive")
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], PendingQuestion] = {}

    def begin(self, user_id: UserId, chat_id: ChatId, transcript_id: TranscriptId) -> None:
        self._items[(user_id.value, chat_id.value)] = PendingQuestion(
            transcript_id,
            self._monotonic() + self._ttl_seconds,
        )

    def pop(self, user_id: UserId, chat_id: ChatId) -> TranscriptId | None:
        item = self._items.pop((user_id.value, chat_id.value), None)
        if item is None or item.expires_at <= self._monotonic():
            return None
        return item.transcript_id

    def pending(self, user_id: UserId, chat_id: ChatId) -> bool:
        item = self._items.get((user_id.value, chat_id.value))
        if item is None:
            return False
        if item.expires_at <= self._monotonic():
            self._items.pop((user_id.value, chat_id.value), None)
            return False
        return True


class PendingQuestionFilter(BaseFilter):
    def __init__(self, sessions: KnowledgeQuestionSessions) -> None:
        self._sessions = sessions

    async def __call__(self, message: Message, user_id: UserId, chat_id: ChatId) -> bool:
        return bool(message.text) and self._sessions.pending(user_id, chat_id)


async def handle_summary(
    message: Message,
    knowledge: KnowledgeGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split()
    if len(parts) not in {2, 3}:
        usage = "Используйте: /summary <transcript_id> [short|detailed|study|meeting]"
        raise ValidationError(usage)
    try:
        transcript_id = TranscriptId.parse(parts[1])
        style = SummaryStyle(parts[2]) if len(parts) == 3 else SummaryStyle.SHORT
    except ValueError as error:
        raise ValidationError("Неизвестный стиль summary") from error
    result = await knowledge.summarize(
        transcript_id,
        style,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:knowledge.summary",
    )
    await _answer_queued(message, result)


async def handle_chapters(
    message: Message,
    knowledge: KnowledgeGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split()
    if len(parts) != 2:
        raise ValidationError("Используйте: /chapters <transcript_id>")
    result = await knowledge.chapters(
        TranscriptId.parse(parts[1]),
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:knowledge.chapters",
    )
    await _answer_queued(message, result)


async def handle_answer(
    message: Message,
    knowledge: KnowledgeGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) != 3 or not parts[2].strip():
        raise ValidationError("Используйте: /ask <transcript_id> <вопрос>")
    result = await knowledge.answer(
        TranscriptId.parse(parts[1]),
        parts[2],
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:knowledge.answer",
    )
    await _answer_queued(message, result)


async def _answer_queued(message: Message, result: KnowledgeActionResult) -> None:
    status = "уже в очереди" if result.duplicate else "поставлена в очередь"
    await message.answer(
        f"🧠 Я приняла AI-задачу: {status}. Скоро вернусь с результатом 💜\n"
        f"ID операции: {result.operation_id}"
    )


async def handle_knowledge_callback(
    callback: CallbackQuery,
    knowledge: KnowledgeGateway,
    sessions: KnowledgeQuestionSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("knowledge callback has no data")
    payload = decode_knowledge_callback(callback.data)
    if payload.action is KnowledgeCallbackAction.QUESTION:
        sessions.begin(user_id, chat_id, payload.transcript_id)
        await callback.answer()
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "❓ Напишите вопрос по транскрипту одним сообщением. "
                "Я внимательно изучу текст и постараюсь ответить точно 💜"
            )
        return
    if payload.action is KnowledgeCallbackAction.SUMMARY:
        result = await knowledge.summarize(
            payload.transcript_id,
            SummaryStyle.SHORT,
            owner_user_id=user_id,
            chat_id=chat_id.value,
            idempotency_key=f"telegram:{chat_id}:{callback.id}:knowledge.summary",
        )
    else:
        result = await knowledge.chapters(
            payload.transcript_id,
            owner_user_id=user_id,
            chat_id=chat_id.value,
            idempotency_key=f"telegram:{chat_id}:{callback.id}:knowledge.chapters",
        )
    await callback.answer("Я приняла AI-задачу ✨")
    if isinstance(callback.message, Message):
        await _answer_queued(callback.message, result)


async def handle_pending_question(
    message: Message,
    knowledge: KnowledgeGateway,
    sessions: KnowledgeQuestionSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    transcript_id = sessions.pop(user_id, chat_id)
    if transcript_id is None:
        raise ValidationError("Я больше не жду вопрос. Нажмите кнопку ещё раз, пожалуйста.")
    question = (message.text or "").strip()
    if not question:
        raise ValidationError("Вопрос не может быть пустым")
    result = await knowledge.answer(
        transcript_id,
        question,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:knowledge.answer",
    )
    await _answer_queued(message, result)


def build_knowledge_router(
    knowledge: KnowledgeGateway,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="knowledge")
    sessions = KnowledgeQuestionSessions()

    async def summary(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_summary(message, knowledge, user_id, chat_id)

    async def chapters(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_chapters(message, knowledge, user_id, chat_id)

    async def answer(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_answer(message, knowledge, user_id, chat_id)

    async def callback(
        query: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_knowledge_callback(query, knowledge, sessions, user_id, chat_id)

    async def pending_question(
        message: Message,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_pending_question(message, knowledge, sessions, user_id, chat_id)

    router.message.register(summary, Command("summary"))
    router.message.register(chapters, Command("chapters"))
    router.message.register(answer, Command("ask"))
    router.message.register(pending_question, F.text, PendingQuestionFilter(sessions))
    router.callback_query.register(callback, F.data.startswith("k:"))
    for observer in (router.message, router.callback_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
