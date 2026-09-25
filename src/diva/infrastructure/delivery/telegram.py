"""Telegram artifact delivery with a temporary-link fallback."""

from __future__ import annotations

from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile

from diva.application.ports.files import (
    ArtifactStore,
    DeliveryReceipt,
    DeliveryTarget,
    TemporaryLinkProvider,
)
from diva.core.artifacts import Artifact
from diva.core.errors import ConflictError, TemporaryUnavailableError, ValidationError


class TelegramArtifactDelivery:
    def __init__(
        self,
        bot: Bot,
        store: ArtifactStore,
        link_provider: TemporaryLinkProvider,
        *,
        max_upload_bytes: int,
    ) -> None:
        if max_upload_bytes <= 0:
            raise ValidationError("Telegram delivery limit must be positive")
        self._bot = bot
        self._store = store
        self._link_provider = link_provider
        self._max_upload_bytes = max_upload_bytes

    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt:
        if not await self._store.verify(artifact):
            raise ConflictError("artifact content failed integrity verification")
        if artifact.size_bytes <= self._max_upload_bytes:
            try:
                async with self._store.local_path(artifact) as path:
                    upload = FSInputFile(path, filename=artifact.filename)
                    if artifact.mime_type == "video/mp4":
                        message = await self._bot.send_video(
                            target.chat_id,
                            upload,
                            supports_streaming=True,
                        )
                    elif artifact.mime_type in {"audio/mpeg", "audio/mp4"}:
                        message = await self._bot.send_audio(
                            target.chat_id,
                            upload,
                            title=Path(artifact.filename).stem,
                        )
                    else:
                        message = await self._bot.send_document(target.chat_id, upload)
                return DeliveryReceipt(str(message.message_id), used_temporary_link=False)
            except TelegramAPIError:
                pass
        return await self._deliver_link(artifact, target)

    async def _deliver_link(
        self,
        artifact: Artifact,
        target: DeliveryTarget,
    ) -> DeliveryReceipt:
        link = await self._link_provider.create_link(artifact)
        try:
            message = await self._bot.send_message(
                target.chat_id,
                f"Файл слишком большой для прямой отправки. Временная ссылка: {link}",
            )
        except TelegramAPIError as error:
            raise TemporaryUnavailableError("Telegram artifact delivery failed") from error
        return DeliveryReceipt(str(message.message_id), used_temporary_link=True)
