"""Telegram artifact delivery with a temporary-link fallback."""

from __future__ import annotations

import re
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
from diva.application.ports.media import MediaProbe
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import ConflictError, DivaError, TemporaryUnavailableError, ValidationError

_MEDIA_TITLE_MAX_CHARACTERS = 120
_SOURCE_ID_SUFFIX = re.compile(r"\s+\[[^\[\]\r\n]{1,64}\]$")


class TelegramArtifactDelivery:
    def __init__(
        self,
        bot: Bot,
        store: ArtifactStore,
        link_provider: TemporaryLinkProvider,
        *,
        max_upload_bytes: int,
        media_probe: MediaProbe | None = None,
    ) -> None:
        if max_upload_bytes <= 0:
            raise ValidationError("Telegram delivery limit must be positive")
        self._bot = bot
        self._store = store
        self._link_provider = link_provider
        self._max_upload_bytes = max_upload_bytes
        self._media_probe = media_probe

    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt:
        if not await self._store.verify(artifact):
            raise ConflictError("artifact content failed integrity verification")
        if artifact.size_bytes <= self._max_upload_bytes:
            try:
                async with self._store.local_path(artifact) as path:
                    upload = FSInputFile(path, filename=artifact.filename)
                    if artifact.kind is ArtifactKind.VIDEO:
                        width, height, duration = await self._video_metadata(artifact)
                        try:
                            message = await self._bot.send_video(
                                target.chat_id,
                                upload,
                                caption=_media_caption(artifact.filename, emoji="🎬"),
                                duration=duration,
                                width=width,
                                height=height,
                                supports_streaming=True,
                            )
                        except TelegramAPIError:
                            message = await self._bot.send_document(
                                target.chat_id,
                                FSInputFile(path, filename=artifact.filename),
                                caption=_media_caption(artifact.filename, emoji="🎬"),
                            )
                    elif artifact.kind is ArtifactKind.AUDIO:
                        try:
                            message = await self._bot.send_audio(
                                target.chat_id,
                                upload,
                                caption=_media_caption(artifact.filename, emoji="🎧"),
                                title=_media_title(artifact.filename),
                            )
                        except TelegramAPIError:
                            message = await self._bot.send_document(
                                target.chat_id,
                                FSInputFile(path, filename=artifact.filename),
                                caption=_media_caption(artifact.filename, emoji="🎧"),
                            )
                    else:
                        message = await self._bot.send_document(target.chat_id, upload)
                return DeliveryReceipt(str(message.message_id), used_temporary_link=False)
            except TelegramAPIError:
                pass
        return await self._deliver_link(artifact, target)

    async def _video_metadata(
        self,
        artifact: Artifact,
    ) -> tuple[int | None, int | None, int | None]:
        if self._media_probe is None:
            return None, None, None
        try:
            info = await self._media_probe.inspect(artifact)
        except DivaError:
            return None, None, None
        duration = max(1, round(info.duration_ms / 1_000)) if info.duration_ms > 0 else None
        if info.width is None or info.height is None:
            return None, None, duration
        return info.width, info.height, duration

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


def _media_title(filename: str) -> str:
    """Return a short human title without the downloader's source-id suffix."""

    filename_stem = Path(filename).stem
    title = " ".join(_SOURCE_ID_SUFFIX.sub("", filename_stem).split()) or filename_stem
    if len(title) <= _MEDIA_TITLE_MAX_CHARACTERS:
        return title
    return f"{title[: _MEDIA_TITLE_MAX_CHARACTERS - 1].rstrip()}…"


def _media_caption(filename: str, *, emoji: str) -> str:
    return f"{emoji} {_media_title(filename)}"


class TelegramTextResultDelivery:
    """Delivers generated UTF-8 text as readable Telegram messages, not JSON/files."""

    def __init__(
        self,
        bot: Bot,
        store: ArtifactStore,
        *,
        max_result_bytes: int = 128 * 1024,
        max_message_characters: int = 3_900,
    ) -> None:
        if max_result_bytes <= 0 or not 1_000 <= max_message_characters <= 4_096:
            raise ValidationError("Telegram text delivery limits are invalid")
        self._bot = bot
        self._store = store
        self._max_result_bytes = max_result_bytes
        self._max_message_characters = max_message_characters

    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt:
        if artifact.mime_type != "text/plain":
            raise ValidationError("Telegram text delivery requires a plain-text artifact")
        if not await self._store.verify(artifact):
            raise ConflictError("artifact content failed integrity verification")
        content = bytearray()
        async for chunk in self._store.read_chunks(artifact):
            content.extend(chunk)
            if len(content) > self._max_result_bytes:
                raise ValidationError("generated text is too large for chat delivery")
        try:
            text = bytes(content).decode("utf-8").strip()
        except UnicodeDecodeError as error:
            raise ValidationError("generated text is not valid UTF-8") from error
        if not text:
            raise ValidationError("generated text is empty")
        message_ids: list[str] = []
        try:
            for part in _split_text(text, self._max_message_characters):
                message = await self._bot.send_message(target.chat_id, part)
                message_ids.append(str(message.message_id))
        except TelegramAPIError as error:
            raise TemporaryUnavailableError("Telegram text delivery failed") from error
        return DeliveryReceipt(",".join(message_ids), used_temporary_link=False)


def _split_text(text: str, limit: int) -> tuple[str, ...]:
    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit + 1)
        if split_at < limit // 2:
            split_at = remaining.rfind(" ", 0, limit + 1)
        if split_at <= 0:
            split_at = limit
        parts.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        parts.append(remaining)
    return tuple(parts)
