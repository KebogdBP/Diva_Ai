"""Telegram commands for summaries, chapters and grounded transcript questions."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, TranscriptId, UserId
from diva.intelligence.durable_knowledge import KnowledgeActionResult, KnowledgeGateway
from diva.intelligence.language import SummaryStyle
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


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
    await message.answer(f"AI-задача {status}. ID операции: {result.operation_id}")


def build_knowledge_router(
    knowledge: KnowledgeGateway,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="knowledge")

    async def summary(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_summary(message, knowledge, user_id, chat_id)

    async def chapters(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_chapters(message, knowledge, user_id, chat_id)

    async def answer(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_answer(message, knowledge, user_id, chat_id)

    router.message.register(summary, Command("summary"))
    router.message.register(chapters, Command("chapters"))
    router.message.register(answer, Command("ask"))
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.message.outer_middleware(CorrelationMiddleware())
    router.message.outer_middleware(UserContextMiddleware())
    return router
