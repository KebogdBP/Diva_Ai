from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.application.media_actions import MediaAction, MediaActionResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, OperationId, UserId
from diva.core.media import MediaProgress
from diva.intelligence.durable import TranscriptionActionResult
from diva.intelligence.exports import TranscriptExportFormat
from diva.interfaces.telegram.callback_codec import MediaCallback, encode_media_callback
from diva.interfaces.telegram.media_router import (
    TelegramProgressReporter,
    build_media_router,
    handle_media_callback,
    handle_media_download,
    media_actions_keyboard,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class Shell:
    async def enabled_capabilities(self):
        return ("video.trim", "audio.convert", "video.gif", "image.resize")


class Actions:
    def __init__(self) -> None:
        self.calls = []

    def available_actions(self, artifact):
        return (MediaAction.VIDEO_CONVERT,)

    async def execute(self, action, artifact_id, **kwargs):
        self.calls.append((action, artifact_id, kwargs))
        return MediaActionResult(OperationId(UUID("00000000-0000-4000-8000-000000000002")), False)


class Downloads:
    def __init__(self) -> None:
        self.calls = []

    async def execute(self, module, url, **kwargs):
        self.calls.append((module, url, kwargs))
        return MediaActionResult(OperationId(UUID("00000000-0000-4000-8000-000000000004")), False)


class Transcriptions:
    def available(self, item):
        return True

    async def execute(self, artifact_id, output, **kwargs):
        return TranscriptionActionResult(
            OperationId(UUID("00000000-0000-4000-8000-000000000005")),
            False,
            True,
        )


def artifact() -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("00000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000003")),
        UserId(42),
        ArtifactKind.VIDEO,
        ArtifactRole.INPUT,
        "workspaces/42/op/artifacts/file",
        "video.mp4",
        "video/mp4",
        10,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


@pytest.mark.parametrize(
    ("module", "title", "expected"),
    [
        ("video", "Видео", "обрезка"),
        ("audio", "Аудио", "конвертация"),
        ("image", "Изображения", "изменение размера"),
    ],
)
def test_media_router_exposes_only_its_enabled_menu(module: str, title: str, expected: str) -> None:
    router = build_media_router(module, Shell(), Actions(), Downloads(), RussianPresenter())
    handler = router.message.handlers[0].callback
    message = SimpleNamespace(answer=AsyncMock())
    asyncio.run(handler(message))
    rendered = message.answer.await_args.args[0]
    assert title in rendered
    assert expected in rendered
    assert router.name == module
    assert len(router.callback_query.handlers) == 1
    assert len(router.message.handlers) == (1 if module == "image" else 2)


def test_media_router_rejects_unknown_module() -> None:
    with pytest.raises(ValueError):
        build_media_router("documents", Shell(), Actions(), Downloads(), RussianPresenter())


def test_media_keyboard_contains_compact_artifact_callback() -> None:
    keyboard = media_actions_keyboard(artifact(), Actions())
    assert keyboard is not None
    button = keyboard.inline_keyboard[0][0]
    assert button.text == "MP4"
    assert button.callback_data is not None and button.callback_data.startswith("m:1:vc:")


def test_media_keyboard_adds_every_transcript_export() -> None:
    keyboard = media_actions_keyboard(artifact(), Actions(), Transcriptions())
    assert keyboard is not None
    transcript_buttons = [row[0] for row in keyboard.inline_keyboard[1:]]
    assert len(transcript_buttons) == len(TranscriptExportFormat)
    assert all(button.callback_data.startswith("t:1:") for button in transcript_buttons)


def test_media_callback_starts_typed_action() -> None:
    actions = Actions()
    item = artifact()
    callback = SimpleNamespace(
        id="callback-1",
        data=encode_media_callback(MediaCallback(MediaAction.VIDEO_CONVERT, item.id)),
        answer=AsyncMock(),
        message=None,
    )
    asyncio.run(
        handle_media_callback(callback, actions, UserId(42), ChatId(100))  # type: ignore[arg-type]
    )
    callback.answer.assert_awaited_once_with("Обработка началась")
    assert actions.calls[0][0] is MediaAction.VIDEO_CONVERT
    assert actions.calls[0][2]["idempotency_key"] == "telegram:100:callback-1:vc"


def test_media_callback_requires_data() -> None:
    callback = SimpleNamespace(data=None)
    with pytest.raises(ValidationError):
        asyncio.run(
            handle_media_callback(  # type: ignore[arg-type]
                callback,
                Actions(),
                UserId(42),
                ChatId(100),
            )
        )


def test_media_download_command_runs_typed_download() -> None:
    downloads = Downloads()
    message = SimpleNamespace(
        text="/vdownload https://example.com/watch?v=1",
        message_id=77,
        answer=AsyncMock(),
    )

    asyncio.run(
        handle_media_download(
            message,  # type: ignore[arg-type]
            downloads,  # type: ignore[arg-type]
            "video",
            UserId(42),
            ChatId(100),
        )
    )

    assert downloads.calls[0][0:2] == ("video", "https://example.com/watch?v=1")
    assert downloads.calls[0][2]["idempotency_key"] == "telegram:100:77:video.download"
    message.answer.assert_awaited_once()


@pytest.mark.parametrize("text", [None, "/adownload", "/adownload   "])
def test_media_download_command_requires_url(text: str | None) -> None:
    message = SimpleNamespace(text=text)
    with pytest.raises(ValidationError, match="/adownload"):
        asyncio.run(
            handle_media_download(
                message,  # type: ignore[arg-type]
                Downloads(),  # type: ignore[arg-type]
                "audio",
                UserId(42),
                ChatId(100),
            )
        )


def test_telegram_progress_reporter_throttles_and_always_finishes() -> None:
    edits = AsyncMock()
    moments = iter((0.0, 0.5, 2.1, 2.2))
    reporter = TelegramProgressReporter(
        edits,
        monotonic=lambda: next(moments),
        minimum_interval_seconds=2,
        minimum_fraction_delta=0.05,
    )

    asyncio.run(reporter.report(MediaProgress(10, 100)))
    asyncio.run(reporter.report(MediaProgress(20, 100)))
    asyncio.run(reporter.report(MediaProgress(100, 100)))

    assert [call.args[0] for call in edits.await_args_list] == ["Обработка: 20%", "Обработка: 100%"]


@pytest.mark.parametrize(
    ("interval", "delta"),
    [(-1, 0.1), (1, 0), (1, 1.1)],
)
def test_telegram_progress_reporter_validates_throttle(interval: float, delta: float) -> None:
    with pytest.raises(ValueError):
        TelegramProgressReporter(
            AsyncMock(),
            minimum_interval_seconds=interval,
            minimum_fraction_delta=delta,
        )
