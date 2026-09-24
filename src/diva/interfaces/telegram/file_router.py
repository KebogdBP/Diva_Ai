"""Thin Telegram upload adapter for persisted file intake."""

from __future__ import annotations

from collections.abc import Callable

from aiogram import Bot, F, Router
from aiogram.types import Audio, Document, Message, Video

from diva.application.file_intake import IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.media_actions import MediaActionGateway
from diva.application.ports.files import ContentSource
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.interfaces.telegram.media_router import media_actions_keyboard
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter

type UploadSourceFactory = Callable[[Bot, str, str, str | None], ContentSource]


async def handle_file_upload(
    message: Message,
    workflow: FileIntakeWorkflow,
    policy: IntakePolicy,
    bot: Bot,
    source_factory: UploadSourceFactory,
    user_id: UserId,
    chat_id: ChatId,
    actions: MediaActionGateway,
    transcriptions: TranscriptionGateway | None = None,
) -> None:
    uploaded = _uploaded_file(message)
    source = source_factory(
        bot,
        uploaded.file_id,
        uploaded.file_name or "telegram-file.bin",
        uploaded.mime_type,
    )
    result = await workflow.execute(
        source,
        owner_user_id=user_id,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:file",
        policy=policy,
    )
    if result.duplicate:
        text = f"Файл уже принят. ID операции: {result.operation_id}"
    else:
        text = f"Файл принят и проверен. ID операции: {result.operation_id}"
    await message.answer(
        text,
        reply_markup=media_actions_keyboard(result.artifact, actions, transcriptions),
    )


def build_file_router(
    workflow: FileIntakeWorkflow,
    policy: IntakePolicy,
    bot: Bot,
    presenter: RussianPresenter,
    source_factory: UploadSourceFactory,
    actions: MediaActionGateway,
    transcriptions: TranscriptionGateway | None = None,
) -> Router:
    router = Router(name="file_intake")

    async def upload(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_file_upload(
            message,
            workflow,
            policy,
            bot,
            source_factory,
            user_id,
            chat_id,
            actions,
            transcriptions,
        )

    router.message.register(upload, F.document | F.video | F.audio)
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.message.outer_middleware(CorrelationMiddleware())
    router.message.outer_middleware(UserContextMiddleware())
    return router


def _uploaded_file(message: Message) -> Document | Video | Audio:
    uploaded = message.document or message.video or message.audio
    if uploaded is None:
        raise ValidationError("Telegram message has no supported file")
    return uploaded
