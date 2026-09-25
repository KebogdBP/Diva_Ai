# ruff: noqa: RUF001
"""Telegram commands for summaries, chapters and grounded transcript questions."""

from __future__ import annotations

from uuid import UUID

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, TranscriptId, UserId
from diva.intelligence.durable_knowledge import KnowledgeActionResult, KnowledgeGateway
from diva.intelligence.language import SummaryStyle
from diva.interfaces.telegram.callback_codec import (
    KnowledgeCallback,
    KnowledgeCallbackAction,
    decode_knowledge_callback,
    encode_knowledge_callback,
)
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


class KnowledgeQuestionSessions(AIConversationSessions):
    """Backward-compatible transcript-focused view of shared AI sessions."""

    def begin(
        self,
        user_id: UserId,
        chat_id: ChatId,
        kind_or_transcript: ConversationKind | TranscriptId,
        subject_id: UUID | None = None,
    ) -> None:
        if isinstance(kind_or_transcript, TranscriptId):
            super().begin(
                user_id,
                chat_id,
                ConversationKind.TRANSCRIPT,
                kind_or_transcript.value,
            )
            return
        if subject_id is None:
            raise ValueError("conversation subject ID is required")
        super().begin(user_id, chat_id, kind_or_transcript, subject_id)

    def pending(self, user_id: UserId, chat_id: ChatId) -> bool:
        return self.get(user_id, chat_id, ConversationKind.TRANSCRIPT) is not None


class PendingQuestionFilter(BaseFilter):
    def __init__(self, sessions: AIConversationSessions) -> None:
        self._sessions = sessions

    async def __call__(self, message: Message, user_id: UserId, chat_id: ChatId) -> bool:
        text = (message.text or "").strip()
        return (
            bool(text)
            and not text.startswith("/")
            and not text.startswith(("http://", "https://"))
            and self._sessions.get(user_id, chat_id, ConversationKind.TRANSCRIPT) is not None
        )


async def handle_summary(
    message: Message,
    knowledge: KnowledgeGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split()
    if len(parts) not in {2, 3}:
        raise ValidationError(
            "📝 Откройте готовый транскрипт и нажмите кнопку «Краткое содержание»."
        )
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
        raise ValidationError("🧭 Откройте готовый транскрипт и нажмите «Главы и таймкоды».")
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
        raise ValidationError("❓ Откройте готовый транскрипт и нажмите «Задать вопрос».")
    result = await knowledge.answer(
        TranscriptId.parse(parts[1]),
        parts[2],
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:knowledge.answer",
    )
    await _answer_queued(message, result)


async def _answer_queued(message: Message, result: KnowledgeActionResult) -> None:
    await message.answer(accepted_message(duplicate=result.duplicate))


async def handle_knowledge_callback(
    callback: CallbackQuery,
    knowledge: KnowledgeGateway,
    sessions: AIConversationSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("knowledge callback has no data")
    payload = decode_knowledge_callback(callback.data)
    if payload.action is KnowledgeCallbackAction.END:
        sessions.clear(user_id, chat_id)
        await callback.answer("Диалог завершён")
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "✅ Я завершила разговор об этом материале. Когда захотите продолжить — "
                "снова нажмите «Задать вопрос» 💜"
            )
        return
    if payload.action is KnowledgeCallbackAction.QUESTION:
        sessions.begin(
            user_id,
            chat_id,
            ConversationKind.TRANSCRIPT,
            payload.transcript_id.value,
        )
        await callback.answer()
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "❓ Теперь можно спрашивать меня об этом материале обычными сообщениями.\n\n"
                "Я отвечаю только по его содержанию и сохраняю этот контекст 15 минут. "
                "Когда закончите, нажмите «Завершить разговор» 💜",
                reply_markup=_end_conversation_keyboard(payload.transcript_id),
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
    sessions: AIConversationSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    context = sessions.get(user_id, chat_id, ConversationKind.TRANSCRIPT)
    if context is None:
        raise ValidationError("Я больше не жду вопрос. Нажмите кнопку ещё раз, пожалуйста.")
    transcript_id = TranscriptId(context.subject_id)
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
    sessions.refresh(user_id, chat_id)
    await _answer_queued(message, result)


def build_knowledge_router(
    knowledge: KnowledgeGateway,
    presenter: RussianPresenter,
    sessions: AIConversationSessions | None = None,
) -> Router:
    router = Router(name="knowledge")
    sessions = sessions or AIConversationSessions()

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


def _end_conversation_keyboard(transcript_id: TranscriptId) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Завершить разговор",
                    callback_data=encode_knowledge_callback(
                        KnowledgeCallback(KnowledgeCallbackAction.END, transcript_id)
                    ),
                )
            ]
        ]
    )
