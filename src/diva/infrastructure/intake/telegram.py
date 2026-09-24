"""Streaming Telegram file source without buffering the whole upload."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNotFound

from diva.application.ports.files import IncomingContent
from diva.core.errors import TemporaryUnavailableError, ValidationError


class TelegramContentSource:
    def __init__(
        self,
        bot: Bot,
        *,
        file_id: str,
        filename: str,
        declared_mime_type: str | None,
        chunk_size: int = 64 * 1024,
        timeout_seconds: int = 30,
    ) -> None:
        if not file_id.strip():
            raise ValidationError("Telegram file ID must not be empty")
        if chunk_size <= 0 or timeout_seconds <= 0:
            raise ValidationError("Telegram streaming limits must be positive")
        self._bot = bot
        self._file_id = file_id
        self._filename = filename
        self._declared_mime_type = declared_mime_type
        self._chunk_size = chunk_size
        self._timeout_seconds = timeout_seconds

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        stream: AsyncGenerator[bytes] | None = None
        try:
            file = await self._bot.get_file(
                self._file_id,
                request_timeout=self._timeout_seconds,
            )
            if file.file_path is None:
                raise TemporaryUnavailableError("Telegram did not return a file path")
            if self._bot.session.api.is_local:
                local_path = Path(self._bot.session.api.wrap_local_file.to_local(file.file_path))
                stream = _local_file_chunks(local_path, self._chunk_size)
            else:
                url = self._bot.session.api.file_url(self._bot.token, file.file_path)
                stream = self._bot.session.stream_content(
                    url,
                    timeout=self._timeout_seconds,
                    chunk_size=self._chunk_size,
                    raise_for_status=True,
                )
            checked = _checked_chunks(stream, file.file_size)
            yield IncomingContent(
                _safe_filename(self._filename),
                self._declared_mime_type,
                file.file_size,
                checked,
            )
        except (TelegramBadRequest, TelegramNotFound) as error:
            raise ValidationError("Telegram file is unavailable") from error
        except TelegramAPIError as error:
            raise TemporaryUnavailableError("Telegram file download failed") from error
        except (OSError, ValueError) as error:
            raise TemporaryUnavailableError("Telegram local file is unavailable") from error
        finally:
            if stream is not None:
                await stream.aclose()


async def _checked_chunks(
    stream: AsyncIterator[bytes],
    declared_size: int | None,
) -> AsyncIterator[bytes]:
    received = 0
    async for chunk in stream:
        received += len(chunk)
        yield chunk
    if declared_size is not None and received != declared_size:
        raise TemporaryUnavailableError("Telegram file download was incomplete")


async def _local_file_chunks(path: Path, chunk_size: int) -> AsyncGenerator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)


def _safe_filename(filename: str) -> str:
    normalized = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not normalized or normalized in {".", ".."} or "\x00" in normalized:
        return "telegram-file.bin"
    return normalized
