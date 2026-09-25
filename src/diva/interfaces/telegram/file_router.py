# ruff: noqa: RUF001
"""Thin Telegram upload adapter for persisted file intake."""

from __future__ import annotations

from collections.abc import Callable

from aiogram import Bot, F, Router
from aiogram.types import Audio, Document, Message, PhotoSize, Video

from diva.application.file_intake import IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.media_actions import MediaActionGateway
from diva.application.ports.files import ContentSource
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.intelligence.durable import TranscriptionGateway
from diva.intelligence.durable_advanced import AdvancedGateway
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
    advanced: AdvancedGateway | None = None,
) -> None:
    uploaded = _uploaded_file(message)
    is_photo = isinstance(uploaded, PhotoSize)
    source = source_factory(
        bot,
        uploaded.file_id,
        "telegram-image.jpg"
        if is_photo
        else (getattr(uploaded, "file_name", None) or "telegram-file.bin"),
        "image/jpeg" if is_photo else getattr(uploaded, "mime_type", None),
    )
    result = await workflow.execute(
        source,
        owner_user_id=user_id,
        idempotency_key=f"telegram:{chat_id}:{message.message_id}:file",
        policy=policy,
    )
    prefix = (
        "💜 Я уже получила этот файл." if result.duplicate else "✅ Я получила и проверила файл."
    )
    keyboard = media_actions_keyboard(result.artifact, actions, transcriptions, advanced)
    text = f"{prefix}\n📎 {result.artifact.filename}\n\n" + (
        "Что мне сделать с ним? Выберите кнопку 👇"
        if keyboard is not None
        else "Пока я не умею работать с этим форматом 🙈"
    )
    await message.answer(
        text,
        reply_markup=keyboard,
    )


def build_file_router(
    workflow: FileIntakeWorkflow,
    policy: IntakePolicy,
    bot: Bot,
    presenter: RussianPresenter,
    source_factory: UploadSourceFactory,
    actions: MediaActionGateway,
    transcriptions: TranscriptionGateway | None = None,
    advanced: AdvancedGateway | None = None,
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
            advanced,
        )

    router.message.register(upload, F.document | F.video | F.audio | F.photo)
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.message.outer_middleware(CorrelationMiddleware())
    router.message.outer_middleware(UserContextMiddleware())
    return router


def _uploaded_file(message: Message) -> Document | Video | Audio | PhotoSize:
    uploaded = message.document or message.video or message.audio
    photos = getattr(message, "photo", None)
    if uploaded is None and photos:
        photo = photos[-1]
        return PhotoSize(
            file_id=photo.file_id,
            file_unique_id=photo.file_unique_id,
            width=photo.width,
            height=photo.height,
            file_size=photo.file_size,
        )
    if uploaded is None:
        raise ValidationError("Telegram message has no supported file")
    return uploaded
