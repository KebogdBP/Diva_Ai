# ruff: noqa: RUF001
"""Telegram callback adapter for durable transcript exports."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, TranscriptId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.interfaces.telegram.callback_codec import (
    KnowledgeCallback,
    KnowledgeCallbackAction,
    decode_transcription_callback,
    encode_knowledge_callback,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


def knowledge_actions_keyboard(transcript_id: TranscriptId) -> InlineKeyboardMarkup:
    actions = (
        ("📝 Краткое содержание", KnowledgeCallbackAction.SUMMARY),
        ("🧭 Главы и таймкоды", KnowledgeCallbackAction.CHAPTERS),
        ("❓ Задать вопрос", KnowledgeCallbackAction.QUESTION),
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=encode_knowledge_callback(
                        KnowledgeCallback(action, transcript_id)
                    ),
                )
            ]
            for label, action in actions
        ]
    )


class TelegramTranscriptReadyNotifier:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def notify(self, chat_id: int, transcript_id: TranscriptId) -> None:
        await self._bot.send_message(
            chat_id,
            "✅ Я подготовила транскрипт! Что сделать с текстом дальше? 💜",
            reply_markup=knowledge_actions_keyboard(transcript_id),
        )


async def handle_transcription_callback(
    callback: CallbackQuery,
    transcriptions: TranscriptionGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("transcription callback has no data")
    payload = decode_transcription_callback(callback.data)
    await callback.answer("Я приняла транскрибацию ✨")
    result = await transcriptions.execute(
        payload.artifact_id,
        payload.output,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=(f"telegram:{chat_id}:{callback.id}:transcript:{payload.output.value}"),
    )
    if isinstance(callback.message, Message):
        status = "уже в очереди" if result.duplicate else "поставлена в очередь"
        await callback.message.answer(
            f"🎙 Я приняла транскрибацию: {status}.\nID операции: {result.operation_id}"
        )


def build_transcription_router(
    transcriptions: TranscriptionGateway,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="transcription")

    async def callback(
        query: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_transcription_callback(query, transcriptions, user_id, chat_id)

    router.callback_query.register(callback, F.data.startswith("t:"))
    router.callback_query.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.callback_query.outer_middleware(CorrelationMiddleware())
    router.callback_query.outer_middleware(UserContextMiddleware())
    return router
