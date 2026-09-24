from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import GetFile

from diva.core.errors import TemporaryUnavailableError, ValidationError
from diva.infrastructure.intake.telegram import TelegramContentSource


class Api:
    is_local = False

    def file_url(self, token: str, path: str) -> str:
        return f"https://api.telegram.test/file/{path}"


class Session:
    def __init__(self, chunks: tuple[bytes, ...]) -> None:
        self.api = Api()
        self.chunks = chunks
        self.closed = False

    async def _stream(self):
        try:
            for chunk in self.chunks:
                yield chunk
        finally:
            self.closed = True

    def stream_content(self, *args, **kwargs):
        return self._stream()


def bot(*chunks: bytes, file_size: int | None = None, file_path: str | None = "path"):
    session = Session(chunks)
    instance = SimpleNamespace(
        token="123456:TEST_TOKEN",  # noqa: S106 - inert Telegram-format fixture
        session=session,
        get_file=AsyncMock(),
    )
    instance.get_file.return_value = SimpleNamespace(file_size=file_size, file_path=file_path)
    return instance, session


def test_streams_telegram_file_and_sanitizes_filename() -> None:
    async def scenario() -> None:
        instance, session = bot(b"one", b"two", file_size=6)
        source = TelegramContentSource(
            instance,
            file_id="file-id",
            filename="../../unsafe.txt",
            declared_mime_type="text/plain",
            chunk_size=3,
            timeout_seconds=5,
        )
        async with source.open() as incoming:
            assert incoming.filename == "unsafe.txt"
            assert incoming.declared_size_bytes == 6
            assert b"".join([chunk async for chunk in incoming.chunks]) == b"onetwo"
        assert session.closed

    asyncio.run(scenario())


def test_streams_local_bot_api_file_without_building_token_url(tmp_path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"local-video")
    instance, session = bot(file_size=11, file_path="/var/lib/telegram-bot-api/video.mp4")
    session.api = SimpleNamespace(
        is_local=True,
        wrap_local_file=SimpleNamespace(to_local=lambda path: media),
    )
    source = TelegramContentSource(
        instance,
        file_id="file-id",
        filename="video.mp4",
        declared_mime_type="video/mp4",
        chunk_size=3,
    )

    async def scenario() -> bytes:
        async with source.open() as incoming:
            return b"".join([chunk async for chunk in incoming.chunks])

    assert asyncio.run(scenario()) == b"local-video"


@pytest.mark.parametrize("filename", ["", ".", "bad\x00name"])
def test_unsafe_filename_uses_fallback(filename: str) -> None:
    async def scenario() -> None:
        instance, _ = bot(b"x", file_size=1)
        source = TelegramContentSource(
            instance,
            file_id="id",
            filename=filename,
            declared_mime_type=None,
        )
        async with source.open() as incoming:
            assert incoming.filename == "telegram-file.bin"

    asyncio.run(scenario())


def test_missing_path_and_partial_stream_are_temporary_failures() -> None:
    async def missing_path() -> None:
        instance, _ = bot(file_path=None)
        source = TelegramContentSource(
            instance, file_id="id", filename="x", declared_mime_type=None
        )
        async with source.open():
            pass

    with pytest.raises(TemporaryUnavailableError, match="file path"):
        asyncio.run(missing_path())

    async def partial() -> None:
        instance, _ = bot(b"short", file_size=10)
        source = TelegramContentSource(
            instance, file_id="id", filename="x", declared_mime_type=None
        )
        async with source.open() as incoming:
            _ = [chunk async for chunk in incoming.chunks]

    with pytest.raises(TemporaryUnavailableError, match="incomplete"):
        asyncio.run(partial())


def test_telegram_api_errors_are_classified() -> None:
    async def scenario(error: Exception) -> None:
        instance, _ = bot()
        instance.get_file.side_effect = error
        source = TelegramContentSource(
            instance, file_id="id", filename="x", declared_mime_type=None
        )
        async with source.open():
            pass

    method = GetFile(file_id="id")
    with pytest.raises(ValidationError):
        asyncio.run(scenario(TelegramBadRequest(method, "bad file")))
    with pytest.raises(TemporaryUnavailableError):
        asyncio.run(scenario(TelegramNetworkError(method, "network")))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"file_id": " "},
        {"file_id": "id", "chunk_size": 0},
        {"file_id": "id", "timeout_seconds": 0},
    ],
)
def test_constructor_validates_input(kwargs: dict[str, object]) -> None:
    instance, _ = bot()
    with pytest.raises(ValidationError):
        TelegramContentSource(
            instance,
            filename="x",
            declared_mime_type=None,
            **kwargs,
        )
