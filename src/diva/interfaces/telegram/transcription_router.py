# ruff: noqa: RUF001
"""Telegram callback adapter for durable transcript exports."""

from __future__ import annotations

from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, TranscriptId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.intelligence.durable_advanced import AdvancedTask
from diva.intelligence.durable_text_export import TextExportGateway, TextExportSubject
from diva.intelligence.text_exports import TextExportFormat
from diva.interfaces.telegram.callback_codec import (
    AdvancedCallback,
    KnowledgeCallback,
    KnowledgeCallbackAction,
    TextExportCallback,
    TextExportCallbackAction,
    decode_text_export_callback,
    decode_transcription_callback,
    encode_advanced_callback,
    encode_knowledge_callback,
    encode_text_export_callback,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter, accepted_message


def knowledge_actions_keyboard(transcript_id: TranscriptId) -> InlineKeyboardMarkup:
    actions = (
        ("🧠 Проанализировать с AI", KnowledgeCallbackAction.SUMMARY),
        ("❓ Задать вопрос", KnowledgeCallbackAction.QUESTION),
    )
    rows = [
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
    rows.append(
        [
            InlineKeyboardButton(
                text="🔄 Конвертировать",
                callback_data=encode_text_export_callback(
                    TextExportCallback(
                        TextExportCallbackAction.MENU,
                        TextExportSubject.TRANSCRIPT,
                        transcript_id.value,
                    )
                ),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def text_export_keyboard(
    subject: TextExportSubject,
    subject_id: UUID,
) -> InlineKeyboardMarkup:
    formats = (
        ("📄 PDF", TextExportCallbackAction.PDF),
        ("📝 DOCX", TextExportCallbackAction.DOCX),
        ("📃 TXT", TextExportCallbackAction.TXT),
        ("⌨️ Markdown", TextExportCallbackAction.MARKDOWN),
    )
    buttons = [
        InlineKeyboardButton(
            text=label,
            callback_data=encode_text_export_callback(
                TextExportCallback(action, subject, subject_id)
            ),
        )
        for label, action in formats
    ]
    return InlineKeyboardMarkup(inline_keyboard=[buttons[:2], buttons[2:]])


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
            ("🧠 Проанализировать с AI", AdvancedTask.COMMENTS_ANALYZE),
            ("❓ Задать вопрос", AdvancedTask.COMMENTS_ANSWER),
        )
        rows = [
                [
                    InlineKeyboardButton(
                        text=label,
                        callback_data=encode_advanced_callback(AdvancedCallback(task, artifact_id)),
                    )
                ]
                for label, task in actions
            ]
        rows.append(
            [
                InlineKeyboardButton(
                    text="🔄 Конвертировать",
                    callback_data=encode_text_export_callback(
                        TextExportCallback(
                            TextExportCallbackAction.MENU,
                            TextExportSubject.ARTIFACT,
                            artifact_id.value,
                        )
                    ),
                )
            ]
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
        status = (
            "✅ Комментарии собраны и переведены на русский! 🇷🇺"
            if translated
            else "✅ Комментарии собраны!"
        )
        await self._bot.send_message(
            chat_id,
            f"{status} Выберите, как я могу помочь с обсуждением 💬\n\n"
            "Я могу проанализировать мнения, ответить на ваши вопросы по обсуждению "
            "или сохранить комментарии в удобном формате 💜",
            reply_markup=keyboard,
        )


async def handle_text_export_callback(
    callback: CallbackQuery,
    exports: TextExportGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("text export callback has no data")
    payload = decode_text_export_callback(callback.data)
    if payload.action is TextExportCallbackAction.MENU:
        await callback.answer("Выберите формат ✨")
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "🔄 В какой формат сохранить текст?",
                reply_markup=text_export_keyboard(payload.subject, payload.subject_id),
            )
        return
    output = TextExportFormat(payload.action.value)
    subject_id: TranscriptId | ArtifactId
    if payload.subject is TextExportSubject.TRANSCRIPT:
        subject_id = TranscriptId(payload.subject_id)
    else:
        subject_id = ArtifactId(payload.subject_id)
    result = await exports.execute(
        payload.subject,
        subject_id,
        output,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=f"telegram:{chat_id}:{callback.id}:text_export:{output.value}",
    )
    await callback.answer("Готовлю файл ✨")
    if isinstance(callback.message, Message):
        await callback.message.answer(accepted_message(duplicate=result.duplicate))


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
    text_exports: TextExportGateway | None = None,
) -> Router:
    router = Router(name="transcription")

    async def callback(
        query: CallbackQuery,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_transcription_callback(query, transcriptions, user_id, chat_id)

    router.callback_query.register(callback, F.data.startswith("t:"))
    if text_exports is not None:
        async def export_callback(
            query: CallbackQuery,
            user_id: UserId,
            chat_id: ChatId,
        ) -> None:
            await handle_text_export_callback(query, text_exports, user_id, chat_id)

        router.callback_query.register(export_callback, F.data.startswith("e:"))
    router.callback_query.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.callback_query.outer_middleware(CorrelationMiddleware())
    router.callback_query.outer_middleware(UserContextMiddleware())
    return router
