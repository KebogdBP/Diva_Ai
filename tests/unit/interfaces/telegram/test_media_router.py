from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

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
    MediaCoverSessions,
    MediaTrimSessions,
    TelegramProgressReporter,
    build_media_router,
    conversion_formats_keyboard,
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
    assert button.text == "🔄 Конвертировать видео"
    assert button.callback_data is not None and button.callback_data.startswith("m:1:vc:")


def test_media_keyboard_describes_exact_trim_instead_of_fixed_preview() -> None:
    class TrimActions(Actions):
        def available_actions(self, artifact):
            return (MediaAction.VIDEO_TRIM,)

    keyboard = media_actions_keyboard(artifact(), TrimActions())

    assert keyboard is not None
    assert keyboard.inline_keyboard[0][0].text == "✂️ Обрезать видео"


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
        data=encode_media_callback(MediaCallback(MediaAction.VIDEO_TO_MP4, item.id)),
        answer=AsyncMock(),
        message=None,
    )
    asyncio.run(
        handle_media_callback(callback, actions, UserId(42), ChatId(100))  # type: ignore[arg-type]
    )
    callback.answer.assert_awaited_once_with("Я начала обработку ✨")
    assert actions.calls[0][0] is MediaAction.VIDEO_TO_MP4
    assert actions.calls[0][2]["idempotency_key"] == "telegram:100:callback-1:v4"


def test_convert_callback_opens_format_menu_without_enqueuing(monkeypatch) -> None:
    item = artifact()
    message = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
    )
    callback = CallbackQuery(
        id="callback-convert",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=message,
        data=encode_media_callback(MediaCallback(MediaAction.VIDEO_CONVERT, item.id)),
    )
    answer = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "answer", send)
    actions = Actions()

    asyncio.run(handle_media_callback(callback, actions, UserId(42), ChatId(100)))

    assert not actions.calls
    assert "формат" in send.await_args.args[0]
    keyboard = send.await_args.kwargs["reply_markup"]
    assert [button.text for row in keyboard.inline_keyboard for button in row][:4] == [
        "🎬 MP4",
        "🎬 WebM",
        "🎬 MOV",
        "🎬 MKV",
    ]


def test_cover_callback_waits_for_image_without_enqueuing(monkeypatch) -> None:
    item = artifact(ArtifactKind.AUDIO)
    message = Message(
        message_id=12,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
    )
    callback = CallbackQuery(
        id="callback-cover",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=message,
        data=encode_media_callback(MediaCallback(MediaAction.AUDIO_COVER, item.id)),
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    send = AsyncMock()
    monkeypatch.setattr(Message, "answer", send)
    sessions = MediaCoverSessions()
    actions = Actions()

    asyncio.run(
        handle_media_callback(
            callback,
            actions,
            UserId(42),
            ChatId(100),
            cover_sessions=sessions,
        )
    )

    assert not actions.calls
    state = sessions.get(UserId(42), ChatId(100))
    assert state is not None and state.artifact_id == item.id
    assert "Пришлите обложку" in send.await_args.args[0]


def test_conversion_format_keyboard_offers_audio_formats_and_back() -> None:
    keyboard = conversion_formats_keyboard(artifact(ArtifactKind.AUDIO).id, audio=True)
    buttons = [button for row in keyboard.inline_keyboard for button in row]

    assert [button.text for button in buttons[:-1]] == [
        "🎵 MP3",
        "🎵 WAV",
        "🎵 M4A",
        "🎵 FLAC",
        "🎵 OGG",
        "🎵 OPUS",
    ]
    assert buttons[-1].text == "⬅️ Назад"
    assert buttons[-1].callback_data is not None and ":mb:" in buttons[-1].callback_data


def test_media_cover_sessions_are_bounded_and_expire() -> None:
    now = [10.0]
    with pytest.raises(ValueError, match="positive"):
        MediaCoverSessions(ttl_seconds=0)
    sessions = MediaCoverSessions(ttl_seconds=5, max_sessions=1, monotonic=lambda: now[0])
    with pytest.raises(ValueError, match="cover action"):
        sessions.begin(
            UserId(1),
            ChatId(10),
            action=MediaAction.AUDIO_TRIM,
            artifact_id=artifact(ArtifactKind.AUDIO).id,
        )
    sessions.begin(
        UserId(1),
        ChatId(10),
        action=MediaAction.AUDIO_COVER,
        artifact_id=artifact(ArtifactKind.AUDIO).id,
    )
    assert sessions.get(UserId(1), ChatId(10)) is not None
    sessions.begin(
        UserId(2),
        ChatId(20),
        action=MediaAction.VIDEO_COVER,
        artifact_id=artifact().id,
    )
    assert sessions.get(UserId(1), ChatId(10)) is None
    sessions.clear(UserId(2), ChatId(20))
    assert sessions.get(UserId(2), ChatId(20)) is None
    sessions.begin(
        UserId(2),
        ChatId(20),
        action=MediaAction.VIDEO_COVER,
        artifact_id=artifact().id,
    )
    now[0] = 16.0
    assert sessions.get(UserId(2), ChatId(20)) is None


def test_media_menu_back_returns_to_original_file(monkeypatch) -> None:
    item = artifact()
    message = Message(
        message_id=15,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Форматы",
    )
    callback = CallbackQuery(
        id="callback-back",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=message,
        data=encode_media_callback(MediaCallback(MediaAction.MENU_BACK, item.id)),
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    edit = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit)

    asyncio.run(handle_media_callback(callback, Actions(), UserId(42), ChatId(100)))

    assert "исходному файлу" in edit.await_args.args[0]


def test_media_trim_callback_starts_time_dialog_without_enqueuing(monkeypatch) -> None:
    item = artifact()
    message = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
    )
    callback = CallbackQuery(
        id="callback-trim",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=message,
        data=encode_media_callback(MediaCallback(MediaAction.VIDEO_TRIM, item.id)),
    )
    answer = AsyncMock()
    edit_text = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", edit_text)
    sessions = MediaTrimSessions()
    actions = Actions()

    asyncio.run(
        handle_media_callback(
            callback,
            actions,
            UserId(42),
            ChatId(100),
            sessions,
        )
    )

    assert not actions.calls
    state = sessions.get(UserId(42), ChatId(100))
    assert state is not None and state.artifact_id == item.id
    assert state.action is MediaAction.VIDEO_TRIM
    assert "момента" in edit_text.await_args.args[0]
    assert edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "l:c"


def test_media_trim_sessions_are_validated_bounded_and_expire() -> None:
    now = [10.0]
    with pytest.raises(ValueError, match="positive"):
        MediaTrimSessions(ttl_seconds=0)
    sessions = MediaTrimSessions(ttl_seconds=5, max_sessions=1, monotonic=lambda: now[0])
    with pytest.raises(ValueError, match="trim action"):
        sessions.begin(
            UserId(1),
            ChatId(10),
            action=MediaAction.VIDEO_CONVERT,
            artifact_id=artifact().id,
            source_message_id=1,
        )
    sessions.begin(
        UserId(1),
        ChatId(10),
        action=MediaAction.VIDEO_TRIM,
        artifact_id=artifact().id,
        source_message_id=1,
    )
    sessions.begin(
        UserId(2),
        ChatId(20),
        action=MediaAction.AUDIO_TRIM,
        artifact_id=artifact().id,
        source_message_id=2,
    )
    assert sessions.get(UserId(1), ChatId(10)) is None
    now[0] = 16.0
    assert sessions.get(UserId(2), ChatId(20)) is None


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
