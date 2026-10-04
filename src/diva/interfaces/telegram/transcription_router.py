# ruff: noqa: RUF001
"""Telegram callback adapter for durable transcript exports."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, TranscriptId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.intelligence.durable_advanced import AdvancedTask
from diva.interfaces.telegram.callback_codec import (
    AdvancedCallback,
    KnowledgeCallback,
    KnowledgeCallbackAction,
    decode_transcription_callback,
    encode_advanced_callback,
    encode_knowledge_callback,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter, accepted_message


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


class TelegramUrlContentReadyNotifier:
    def __init__(
        self,
        bot: Bot,
        *,
        knowledge_enabled: bool,
        comments_analysis_enabled: bool,
    ) -> None:
        self._bot = bot
        self._knowledge_enabled = knowledge_enabled
        self._comments_analysis_enabled = comments_analysis_enabled

    async def transcript_ready(self, chat_id: int, transcript_id: TranscriptId) -> None:
        if not self._knowledge_enabled:
            return
        await self._bot.send_message(
            chat_id,
            "✅ Субтитры и транскрипт готовы! Теперь я могу проанализировать материал 💜",
            reply_markup=knowledge_actions_keyboard(transcript_id),
        )

    async def comments_ready(
        self,
        chat_id: int,
        artifact_id: ArtifactId,
        *,
        translated: bool,
    ) -> None:
        if not self._comments_analysis_enabled:
            return
        actions = (
            ("🧠 Анализ мнений", AdvancedTask.COMMENTS_ANALYZE),
            ("📝 Суммировать обсуждение", AdvancedTask.COMMENTS_SUMMARIZE),
            ("⭐ Популярные комментарии", AdvancedTask.COMMENTS_POPULAR),
            ("❓ Задать свой вопрос", AdvancedTask.COMMENTS_ANSWER),
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=label,
                        callback_data=encode_advanced_callback(AdvancedCallback(task, artifact_id)),
                    )
                ]
                for label, task in actions
            ]
        )
        status = (
            "✅ Комментарии собраны и переведены на русский! 🇷🇺"
            if translated
            else "✅ Комментарии собраны!"
        )
        await self._bot.send_message(
            chat_id,
            f"{status} Выберите, как я могу помочь с обсуждением 💬\n\n"
            "Можно увидеть общую картину, кратко суммировать разговор, найти самые "
            "популярные мнения или начать диалог со мной по этим комментариям 💜",
            reply_markup=keyboard,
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
        await callback.message.answer(accepted_message(duplicate=result.duplicate))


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
