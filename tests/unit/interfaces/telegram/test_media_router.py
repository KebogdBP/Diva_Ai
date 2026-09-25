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
from diva.intelligence.durable_advanced import AdvancedTask
from diva.intelligence.exports import TranscriptExportFormat
from diva.interfaces.telegram.callback_codec import MediaCallback, encode_media_callback
from diva.interfaces.telegram.media_router import (
    TelegramProgressReporter,
    build_media_router,
    handle_media_callback,
    handle_media_download,
    handle_multi_media_action,
    media_actions_keyboard,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class Shell:
    async def enabled_capabilities(self):
        return (
            "video.trim",
            "audio.convert",
            "video.gif",
            "image.resize",
            "document.inspect",
        )


class Actions:
    def __init__(self) -> None:
        self.calls = []

    def available_actions(self, artifact):
        return (MediaAction.VIDEO_CONVERT,)

    async def execute(self, action, artifact_id, **kwargs):
        self.calls.append((action, artifact_id, kwargs))
        return MediaActionResult(OperationId(UUID("00000000-0000-4000-8000-000000000002")), False)

    async def execute_many(self, action, artifact_ids, **kwargs):
        self.calls.append((action, artifact_ids, kwargs))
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


class Advanced:
    def available_tasks(self, item):
        return (AdvancedTask.OCR, AdvancedTask.STYLE)


def artifact(kind: ArtifactKind = ArtifactKind.VIDEO) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("00000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000003")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        "workspaces/42/op/artifacts/file",
        "audio.mp3" if kind is ArtifactKind.AUDIO else "video.mp4",
        "audio/mpeg" if kind is ArtifactKind.AUDIO else "video/mp4",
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
        ("document", "Документы", "анализ"),
    ],
)
def test_media_router_exposes_only_its_enabled_menu(module: str, title: str, expected: str) -> None:
    router = build_media_router(module, Shell(), Actions(), RussianPresenter())
    handler = router.message.handlers[0].callback
    message = SimpleNamespace(answer=AsyncMock())
    asyncio.run(handler(message))
    rendered = message.answer.await_args.args[0]
    assert title in rendered
    assert expected in rendered
    assert router.name == module
    assert len(router.callback_query.handlers) == 1
    assert len(router.message.handlers) == 2


def test_media_router_rejects_unknown_module() -> None:
    with pytest.raises(ValueError):
        build_media_router("documents", Shell(), Actions(), RussianPresenter())


def test_media_keyboard_contains_compact_artifact_callback() -> None:
    keyboard = media_actions_keyboard(artifact(), Actions())
    assert keyboard is not None
    button = keyboard.inline_keyboard[0][0]
    assert button.text == "🎬 Конвертировать в MP4"
    assert button.callback_data is not None and button.callback_data.startswith("m:1:vc:")


def test_media_keyboard_adds_every_transcript_export() -> None:
    keyboard = media_actions_keyboard(artifact(), Actions(), Transcriptions())
    assert keyboard is not None
    transcript_buttons = [row[0] for row in keyboard.inline_keyboard[1:]]
    assert len(transcript_buttons) == len(TranscriptExportFormat)
    assert all(button.callback_data.startswith("t:1:") for button in transcript_buttons)


def test_audio_keyboard_offers_one_clear_transcript_action() -> None:
    keyboard = media_actions_keyboard(
        artifact(ArtifactKind.AUDIO),
        Actions(),
        Transcriptions(),
    )
    assert keyboard is not None
    transcript_buttons = [
        row[0]
        for row in keyboard.inline_keyboard
        if row[0].callback_data and row[0].callback_data.startswith("t:1:")
    ]
    assert len(transcript_buttons) == 1
    assert transcript_buttons[0].text == "📝 Сделать транскрипт"
    assert transcript_buttons[0].callback_data.startswith("t:1:txt:")


def test_media_keyboard_adds_available_ai_actions() -> None:
    keyboard = media_actions_keyboard(artifact(), Actions(), advanced=Advanced())
    assert keyboard is not None
    ai_buttons = [row[0] for row in keyboard.inline_keyboard[1:]]
    assert [button.text for button in ai_buttons] == [
        "🔤 Распознать текст (OCR)",
        "🎨 Стилизовать изображение AI",
    ]
    assert all(button.callback_data.startswith("a:1:") for button in ai_buttons)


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
    callback.answer.assert_awaited_once_with("Я начала обработку ✨")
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


def test_media_download_command_requires_quality_choice() -> None:
    message = SimpleNamespace(
        text="/vdownload https://example.com/watch?v=1",
        message_id=77,
        reply=AsyncMock(),
    )

    asyncio.run(
        handle_media_download(
            message,  # type: ignore[arg-type]
            "video",
        )
    )

    message.reply.assert_awaited_once()
    keyboard = message.reply.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][1].callback_data == "l:v:720"


def test_multi_document_command_parses_artifacts_and_enqueues() -> None:
    actions = Actions()
    first = ArtifactId(UUID("20000000-0000-4000-8000-000000000001"))
    second = ArtifactId(UUID("20000000-0000-4000-8000-000000000002"))
    message = SimpleNamespace(
        text=f"/pdfmerge {first} {second}",
        message_id=77,
        answer=AsyncMock(),
    )

    asyncio.run(
        handle_multi_media_action(
            message,
            actions,
            MediaAction.PDF_MERGE,
            UserId(42),
            ChatId(100),
        )
    )

    assert actions.calls[0][0:2] == (MediaAction.PDF_MERGE, (first, second))
    assert actions.calls[0][2]["idempotency_key"].endswith(":mg")
    message.answer.assert_awaited_once()


@pytest.mark.parametrize(
    ("action", "text"),
    [
        (MediaAction.PDF_MERGE, "/pdfmerge only-one"),
        (MediaAction.IMAGE_TO_PDF, "/imagespdf"),
        (MediaAction.IMAGE_TO_PDF, "/imagespdf invalid"),
    ],
)
def test_multi_document_command_rejects_invalid_input(action: MediaAction, text: str) -> None:
    with pytest.raises(ValidationError):
        asyncio.run(
            handle_multi_media_action(
                SimpleNamespace(text=text),  # type: ignore[arg-type]
                Actions(),
                action,
                UserId(42),
                ChatId(100),
            )
        )


@pytest.mark.parametrize("text", [None, "/adownload", "/adownload   "])
def test_media_download_command_requires_url(text: str | None) -> None:
    message = SimpleNamespace(text=text)
    with pytest.raises(ValidationError, match="/adownload"):
        asyncio.run(
            handle_media_download(
                message,  # type: ignore[arg-type]
                "audio",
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

    assert [call.args[0] for call in edits.await_args_list] == [
        "✨ Я обрабатываю материал: 20%",
        "✨ Я обрабатываю материал: 100%",
    ]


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
