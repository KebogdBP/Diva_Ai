"""Telegram callback adapter for durable transcript exports."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.interfaces.telegram.callback_codec import decode_transcription_callback
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


async def handle_transcription_callback(
    callback: CallbackQuery,
    transcriptions: TranscriptionGateway,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    if callback.data is None:
        raise ValidationError("transcription callback has no data")
    payload = decode_transcription_callback(callback.data)
    await callback.answer("Транскрибация поставлена в очередь")
    result = await transcriptions.execute(
        payload.artifact_id,
        payload.output,
        owner_user_id=user_id,
        chat_id=chat_id.value,
        idempotency_key=(f"telegram:{chat_id}:{callback.id}:transcript:{payload.output.value}"),
    )
    if isinstance(callback.message, Message):
        status = "уже в очереди" if result.duplicate else "поставлена в очередь"
        await callback.message.answer(f"Транскрибация {status}. ID операции: {result.operation_id}")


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
