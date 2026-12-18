from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendAudio, SendDocument, SendMessage, SendVideo

from diva.application.ports.files import DeliveryTarget
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import (
    ConflictError,
    TemporaryUnavailableError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import MediaInfo
from diva.infrastructure.delivery.signed_links import SignedLinkPolicy, SignedTemporaryLinkProvider
from diva.infrastructure.delivery.telegram import (
    TelegramArtifactDelivery,
    TelegramTextResultDelivery,
)

NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.value = now

    def now(self) -> datetime:
        return self.value


def artifact(
    *,
    size: int = 10,
    kind: ArtifactKind = ArtifactKind.TEXT,
    filename: str = "result.txt",
    mime_type: str = "text/plain",
) -> Artifact:
    return Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        UserId(42),
        kind,
        ArtifactRole.RESULT,
        "workspaces/42/00000000-0000-4000-8000-000000000001/artifacts/item",
        filename,
        mime_type,
        size,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


class Store:
    def __init__(self, path: Path, *, valid: bool = True) -> None:
        self.path = path
        self.valid = valid

    async def verify(self, item: Artifact) -> bool:
        return self.valid

    @asynccontextmanager
    async def local_path(self, item: Artifact):
        yield self.path

    async def read_chunks(self, item: Artifact, *, chunk_size: int = 64 * 1024):
        content = self.path.read_bytes()
        for offset in range(0, len(content), chunk_size):
            yield content[offset : offset + chunk_size]


class Links:
    async def create_link(self, item: Artifact) -> str:
        return "https://files.example.test/temporary"


class Probe:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.artifacts: list[Artifact] = []

    async def inspect(self, item: Artifact) -> MediaInfo:
        self.artifacts.append(item)
        if self.error is not None:
            raise self.error
        return MediaInfo(12_400, "mov,mp4", item.size_bytes, width=854, height=480)


def test_signed_link_round_trip_tamper_and_expiry() -> None:
    clock = Clock()
    provider = SignedTemporaryLinkProvider(
        "https://files.example.test/base/",
        b"s" * 32,
        clock,
        SignedLinkPolicy(timedelta(minutes=5)),
    )
    item = artifact()
    link = asyncio.run(provider.create_link(item))
    query = parse_qs(urlsplit(link).query)
    expires = int(query["expires"][0])
    signature = query["signature"][0]

    assert link.startswith(f"https://files.example.test/base/artifacts/{item.id}")
    assert provider.verify(item, expires=expires, signature=signature)
    assert not provider.verify(item, expires=expires, signature="0" * 64)
    clock.value = NOW + timedelta(minutes=6)
    assert not provider.verify(item, expires=expires, signature=signature)


@pytest.mark.parametrize(
    ("base_url", "secret", "policy"),
    [
        ("relative", b"s" * 32, SignedLinkPolicy()),
        ("https://user:pass@example.test", b"s" * 32, SignedLinkPolicy()),
        ("https://example.test", b"short", SignedLinkPolicy()),
    ],
)
def test_signed_link_configuration_is_validated(
    base_url: str,
    secret: bytes,
    policy: SignedLinkPolicy,
) -> None:
    with pytest.raises(ValidationError):
        SignedTemporaryLinkProvider(base_url, secret, Clock(), policy)


def test_signed_link_policy_requires_positive_ttl() -> None:
    with pytest.raises(ValidationError):
        SignedLinkPolicy(timedelta(0))


def test_telegram_delivery_sends_small_file_directly(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    path.write_text("content")
    bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
    bot.send_document.return_value = SimpleNamespace(message_id=10)
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)

    receipt = asyncio.run(delivery.deliver(artifact(), DeliveryTarget(42)))

    assert receipt.external_id == "10"
    assert not receipt.used_temporary_link
    bot.send_document.assert_awaited_once()
    bot.send_message.assert_not_awaited()


def test_telegram_delivery_sends_mp4_as_streamable_video(tmp_path: Path) -> None:
    path = tmp_path / "download.mp4"
    path.write_bytes(b"video")
    bot = SimpleNamespace(
        send_video=AsyncMock(return_value=SimpleNamespace(message_id=12)),
        send_audio=AsyncMock(),
        send_document=AsyncMock(),
        send_message=AsyncMock(),
    )
    probe = Probe()
    delivery = TelegramArtifactDelivery(
        bot,
        Store(path),
        Links(),
        max_upload_bytes=100,
        media_probe=probe,
    )
    item = artifact(
        kind=ArtifactKind.VIDEO,
        filename="Original title [source].mp4",
        mime_type="video/mp4",
    )

    receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

    assert receipt.external_id == "12"
    bot.send_video.assert_awaited_once()
    args, kwargs = bot.send_video.await_args
    assert args[0] == 42
    assert args[1].filename == "Original title [source].mp4"
    assert kwargs["caption"] == "🎬 Original title"
    assert kwargs["supports_streaming"] is True
    assert (kwargs["width"], kwargs["height"], kwargs["duration"]) == (854, 480, 12)
    assert probe.artifacts == [item]
    bot.send_document.assert_not_awaited()


def test_telegram_video_delivery_falls_back_when_probe_fails(tmp_path: Path) -> None:
    path = tmp_path / "download.mp4"
    path.write_bytes(b"video")
    bot = SimpleNamespace(
        send_video=AsyncMock(return_value=SimpleNamespace(message_id=12)),
        send_audio=AsyncMock(),
        send_document=AsyncMock(),
        send_message=AsyncMock(),
    )
    delivery = TelegramArtifactDelivery(
        bot,
        Store(path),
        Links(),
        max_upload_bytes=100,
        media_probe=Probe(UnsupportedInputError("bad media")),
    )
    item = artifact(kind=ArtifactKind.VIDEO, filename="video.mp4", mime_type="video/mp4")

    receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

    assert receipt.external_id == "12"
    _, kwargs = bot.send_video.await_args
    assert kwargs == {
        "caption": "🎬 video",
        "duration": None,
        "width": None,
        "height": None,
        "supports_streaming": True,
    }


def test_telegram_delivery_sends_mp3_with_audio_player_and_title(tmp_path: Path) -> None:
    path = tmp_path / "download.mp3"
    path.write_bytes(b"audio")
    bot = SimpleNamespace(
        send_video=AsyncMock(),
        send_audio=AsyncMock(return_value=SimpleNamespace(message_id=13)),
        send_document=AsyncMock(),
        send_message=AsyncMock(),
    )
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)
    item = artifact(
        kind=ArtifactKind.AUDIO,
        filename="Original song.mp3",
        mime_type="audio/mpeg",
    )

    receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

    assert receipt.external_id == "13"
    args, kwargs = bot.send_audio.await_args
    assert args[0] == 42
    assert args[1].filename == "Original song.mp3"
    assert kwargs["caption"] == "🎧 Original song"
    assert kwargs["title"] == "Original song"
    bot.send_document.assert_not_awaited()


@pytest.mark.parametrize(
    ("kind", "filename", "mime_type", "method"),
    [
        (ArtifactKind.VIDEO, "movie.webm", "video/webm", "send_video"),
        (ArtifactKind.VIDEO, "movie.mov", "video/quicktime", "send_video"),
        (ArtifactKind.VIDEO, "movie.mkv", "video/x-matroska", "send_video"),
        (ArtifactKind.AUDIO, "song.wav", "audio/wav", "send_audio"),
        (ArtifactKind.AUDIO, "song.flac", "audio/flac", "send_audio"),
        (ArtifactKind.AUDIO, "song.ogg", "audio/ogg", "send_audio"),
        (ArtifactKind.AUDIO, "song.opus", "audio/ogg", "send_audio"),
    ],
)
def test_telegram_delivery_uses_players_for_every_media_format(
    tmp_path: Path,
    kind: ArtifactKind,
    filename: str,
    mime_type: str,
    method: str,
) -> None:
    path = tmp_path / filename
    path.write_bytes(b"media")
    bot = SimpleNamespace(
        send_video=AsyncMock(return_value=SimpleNamespace(message_id=20)),
        send_audio=AsyncMock(return_value=SimpleNamespace(message_id=20)),
        send_document=AsyncMock(),
        send_message=AsyncMock(),
    )
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)

    receipt = asyncio.run(
        delivery.deliver(
            artifact(kind=kind, filename=filename, mime_type=mime_type),
            DeliveryTarget(42),
        )
    )

    assert receipt.external_id == "20"
    getattr(bot, method).assert_awaited_once()
    bot.send_document.assert_not_awaited()


@pytest.mark.parametrize(
    ("kind", "filename", "mime_type", "method", "error_method"),
    [
        (
            ArtifactKind.VIDEO,
            "movie.mkv",
            "video/x-matroska",
            "send_video",
            SendVideo(chat_id=42, video="file-id"),
        ),
        (
            ArtifactKind.AUDIO,
            "song.flac",
            "audio/flac",
            "send_audio",
            SendAudio(chat_id=42, audio="file-id"),
        ),
    ],
)
def test_telegram_player_rejection_falls_back_to_document(
    tmp_path: Path,
    kind: ArtifactKind,
    filename: str,
    mime_type: str,
    method: str,
    error_method,
) -> None:
    path = tmp_path / filename
    path.write_bytes(b"media")
    bot = SimpleNamespace(
        send_video=AsyncMock(),
        send_audio=AsyncMock(),
        send_document=AsyncMock(return_value=SimpleNamespace(message_id=21)),
        send_message=AsyncMock(),
    )
    getattr(bot, method).side_effect = TelegramNetworkError(error_method, "rejected")
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)

    receipt = asyncio.run(
        delivery.deliver(
            artifact(kind=kind, filename=filename, mime_type=mime_type),
            DeliveryTarget(42),
        )
    )

    assert receipt.external_id == "21"
    bot.send_document.assert_awaited_once()
    assert bot.send_document.await_args.args[1].filename == filename


def test_telegram_delivery_shortens_long_audio_caption_and_title(tmp_path: Path) -> None:
    path = tmp_path / "download.mp3"
    path.write_bytes(b"audio")
    bot = SimpleNamespace(
        send_video=AsyncMock(),
        send_audio=AsyncMock(return_value=SimpleNamespace(message_id=13)),
        send_document=AsyncMock(),
        send_message=AsyncMock(),
    )
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)
    long_title = "Очень длинное оригинальное название " * 6
    item = artifact(
        kind=ArtifactKind.AUDIO,
        filename=f"{long_title} [source-id].mp3",
        mime_type="audio/mpeg",
    )

    asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

    _, kwargs = bot.send_audio.await_args
    assert kwargs["caption"] == f"🎧 {kwargs['title']}"
    assert len(kwargs["title"]) == 120
    assert kwargs["title"].endswith("…")
    assert "source-id" not in kwargs["title"]


def test_telegram_delivery_uses_link_for_large_file_or_upload_failure(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    path.write_text("content")
    for item, side_effect in (
        (artifact(size=101), None),
        (
            artifact(),
            TelegramNetworkError(
                SendDocument(chat_id=42, document="file-id"),
                "network failed",
            ),
        ),
    ):
        bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
        bot.send_document.side_effect = side_effect
        bot.send_message.return_value = SimpleNamespace(message_id=11)
        delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=100)

        receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

        assert receipt.used_temporary_link
        assert receipt.external_id == "11"


def test_telegram_delivery_rejects_corrupt_content_and_maps_link_failure(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
    with pytest.raises(ValidationError):
        TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=0)
    delivery = TelegramArtifactDelivery(bot, Store(path, valid=False), Links(), max_upload_bytes=1)
    with pytest.raises(ConflictError, match="integrity"):
        asyncio.run(delivery.deliver(artifact(), DeliveryTarget(42)))

    bot.send_message.side_effect = TelegramNetworkError(
        SendMessage(chat_id=42, text="failed"),
        "network failed",
    )
    delivery = TelegramArtifactDelivery(bot, Store(path), Links(), max_upload_bytes=1)
    with pytest.raises(TemporaryUnavailableError, match="delivery"):
        asyncio.run(delivery.deliver(artifact(), DeliveryTarget(42)))


def test_text_result_delivery_sends_readable_split_messages(tmp_path: Path) -> None:
    path = tmp_path / "answer.txt"
    path.write_text("Первый раздел\n" + "слово " * 800)
    bot = SimpleNamespace(
        send_message=AsyncMock(
            side_effect=[SimpleNamespace(message_id=21), SimpleNamespace(message_id=22)]
        )
    )
    delivery = TelegramTextResultDelivery(
        bot,
        Store(path),
        max_message_characters=3_000,
    )
    item = artifact(size=path.stat().st_size, filename="answer.txt")

    receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))

    assert receipt.external_id == "21,22"
    assert bot.send_message.await_count == 2
    assert bot.send_message.await_args_list[0].args[0] == 42
    assert "Первый раздел" in bot.send_message.await_args_list[0].args[1]


def test_text_result_delivery_rejects_non_text_and_corrupt_content(tmp_path: Path) -> None:
    path = tmp_path / "answer.txt"
    path.write_text("answer")
    bot = SimpleNamespace(send_message=AsyncMock())

    with pytest.raises(ValidationError, match="plain-text"):
        asyncio.run(
            TelegramTextResultDelivery(bot, Store(path)).deliver(
                artifact(mime_type="application/json"), DeliveryTarget(42)
            )
        )
    with pytest.raises(ConflictError, match="integrity"):
        asyncio.run(
            TelegramTextResultDelivery(bot, Store(path, valid=False)).deliver(
                artifact(), DeliveryTarget(42)
            )
        )
