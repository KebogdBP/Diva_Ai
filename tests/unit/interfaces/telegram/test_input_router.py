from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

from diva.application.media_actions import MediaAction, MediaActionResult
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, OperationId, UserId
from diva.core.media import TimeRange
from diva.intelligence.durable_url import (
    UrlContentAction,
    UrlContentActionResult,
)
from diva.interfaces.telegram.input_router import (
    UrlTrimSessions,
    audio_delivery_keyboard,
    audio_quality_keyboard,
    build_input_router,
    contains_playlist_reference,
    extract_first_url,
    handle_friendly_text,
    handle_link_callback,
    handle_link_command,
    handle_media_trim_time,
    handle_trim_time,
    link_actions_keyboard,
    parse_time_input,
    video_delivery_keyboard,
    video_quality_keyboard,
)
from diva.interfaces.telegram.media_router import MediaTrimSessions
from diva.interfaces.telegram.presenters import RussianPresenter


class Downloads:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, object]]] = []
        self.urls = {
            OperationId(UUID("00000000-0000-4000-8000-000000000004")): ("https://example.com/video")
        }

    async def source_url(self, operation_id: OperationId, **kwargs):
        return self.urls.get(operation_id)

    async def execute(self, module: str, url: str, **kwargs):
        self.calls.append((module, url, kwargs))
        return MediaActionResult(
            OperationId(UUID("00000000-0000-4000-8000-000000000004")),
            False,
            True,
        )


class Actions:
    def __init__(self) -> None:
        self.calls: list[tuple[MediaAction, ArtifactId, dict[str, object]]] = []

    async def execute(self, action: MediaAction, artifact_id: ArtifactId, **kwargs):
        self.calls.append((action, artifact_id, kwargs))
        return MediaActionResult(
            OperationId(UUID("00000000-0000-4000-8000-000000000007")),
            False,
            True,
        )


class UrlContent:
    def __init__(self) -> None:
        self.calls: list[tuple[UrlContentAction, str, dict[str, object]]] = []

    async def execute(self, action: UrlContentAction, url: str, **kwargs):
        self.calls.append((action, url, kwargs))
        return UrlContentActionResult(
            OperationId(UUID("00000000-0000-4000-8000-000000000006")),
            False,
            True,
        )


def test_plain_link_gets_large_action_buttons() -> None:
    message = SimpleNamespace(
        text="Посмотри https://example.com/watch?v=1.",
        reply=AsyncMock(),
        answer=AsyncMock(),
    )

    asyncio.run(handle_friendly_text(message, RussianPresenter()))  # type: ignore[arg-type]

    message.reply.assert_awaited_once()
    keyboard = message.reply.await_args.kwargs["reply_markup"]
    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "🎬 Скачать видео",
        "🎧 Скачать аудио",
    ]
    assert [button.text for button in keyboard.inline_keyboard[1]] == [
        "📝 Субтитры",
        "💬 Комментарии",
    ]


def test_unknown_text_always_gets_a_helpful_answer() -> None:
    message = SimpleNamespace(text="Что ты умеешь?", reply=AsyncMock(), answer=AsyncMock())

    asyncio.run(handle_friendly_text(message, RussianPresenter()))  # type: ignore[arg-type]

    message.answer.assert_awaited_once()
    assert "ссылку" in message.answer.await_args.args[0]


def test_link_command_without_url_prompts_for_a_selective_reply() -> None:
    message = SimpleNamespace(text="/link@idivaibot", reply=AsyncMock(), answer=AsyncMock())

    asyncio.run(handle_link_command(message, RussianPresenter()))  # type: ignore[arg-type]

    message.reply.assert_awaited_once()
    prompt = message.reply.await_args.args[0]
    force_reply = message.reply.await_args.kwargs["reply_markup"]
    assert "следующим сообщением" in prompt
    assert force_reply.force_reply is True
    assert force_reply.selective is True
    assert force_reply.input_field_placeholder == "Вставьте ссылку для Diva"


def test_link_command_with_url_opens_actions_immediately() -> None:
    message = SimpleNamespace(
        text="/link@idivaibot https://example.com/watch?v=1",
        reply=AsyncMock(),
        answer=AsyncMock(),
    )

    asyncio.run(handle_link_command(message, RussianPresenter()))  # type: ignore[arg-type]

    keyboard = message.reply.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].text == "🎬 Скачать видео"


def test_url_extraction_rejects_credentials_and_trims_punctuation() -> None:
    assert extract_first_url("https://example.com/video).") == "https://example.com/video"
    assert extract_first_url("https://user:pass@example.com/video") is None
    assert extract_first_url("просто текст") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=video&list=PL123",
        "https://www.youtube.com/playlist?list=PL123",
        "https://soundcloud.com/artist/sets/favorites",
    ],
)
def test_playlist_reference_is_detected_from_explicit_url_context(url: str) -> None:
    assert contains_playlist_reference(url)


def test_regular_video_url_is_not_treated_as_a_playlist() -> None:
    assert not contains_playlist_reference("https://www.youtube.com/watch?v=video")


def test_link_callback_starts_selected_download(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-1",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:a:192:f",
    )
    answer = AsyncMock()
    edit_reply_markup = AsyncMock()
    progress_answer = AsyncMock()
    progress_message = SimpleNamespace(edit_text=AsyncMock())
    progress_answer.return_value = progress_message
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "edit_reply_markup", edit_reply_markup)
    monkeypatch.setattr(Message, "answer", progress_answer)
    downloads = Downloads()

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    assert downloads.calls[0][0:2] == ("audio", "https://example.com/video")
    assert downloads.calls[0][2]["audio_bitrate_kbps"] == 192
    assert downloads.calls[0][2]["idempotency_key"] == "telegram:100:10:audio.download:192"
    edit_reply_markup.assert_awaited_once_with(reply_markup=None)


def test_completed_download_can_return_to_the_original_link(monkeypatch) -> None:
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="✨ Бросай новую ссылку.",
    )
    callback = CallbackQuery(
        id="callback-return",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:r:00000000-0000-4000-8000-000000000004",
    )
    answer = AsyncMock()
    edit_text = AsyncMock()
    reply = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", edit_text)
    monkeypatch.setattr(Message, "reply", reply)

    asyncio.run(
        handle_link_callback(
            callback,
            Downloads(),  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    answer.assert_awaited_once_with("Возвращаюсь к ссылке ✨")
    assert "https://example.com/video" in edit_text.await_args.args[0]
    assert reply.await_args.kwargs["reply_markup"] == link_actions_keyboard()


def test_quality_keyboards_offer_video_resolution_and_audio_bitrate() -> None:
    assert [button.text for button in video_quality_keyboard().inline_keyboard[0]] == [
        "📱 480p",
        "📺 720p",
        "🖥 1080p",
    ]
    assert [button.text for row in audio_quality_keyboard().inline_keyboard for button in row][
        :3
    ] == ["🎵 MP3 128", "🎵 MP3 192", "💿 MP3 320"]
    playlist = audio_quality_keyboard(playlist_available=True)
    assert any(
        button.callback_data == "l:ap" and button.text == "🎶 Скачать плейлист целиком"
        for row in playlist.inline_keyboard
        for button in row
    )


def test_audio_menu_offers_playlist_only_for_playlist_link(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://youtube.com/watch?v=video&list=PL123",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-audio-playlist-menu",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:a",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    edit_text = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit_text)

    asyncio.run(
        handle_link_callback(
            callback,
            Downloads(),  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    keyboard = edit_text.await_args.kwargs["reply_markup"]
    assert any(button.callback_data == "l:ap" for row in keyboard.inline_keyboard for button in row)


def test_playlist_button_enqueues_complete_audio_playlist(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://youtube.com/watch?v=video&list=PL123",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Качество?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-audio-playlist",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:ap",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    monkeypatch.setattr(Message, "edit_reply_markup", AsyncMock())
    progress_message = SimpleNamespace(edit_text=AsyncMock())
    monkeypatch.setattr(Message, "answer", AsyncMock(return_value=progress_message))
    downloads = Downloads()

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    module, url, kwargs = downloads.calls[0]
    assert module == "audio_playlist"
    assert url.endswith("list=PL123")
    assert kwargs["audio_bitrate_kbps"] == 192
    assert kwargs["idempotency_key"] == ("telegram:100:10:audio_playlist.download:192")


@pytest.mark.parametrize(
    ("callback_data", "action"),
    [
        ("l:s", UrlContentAction.TRANSCRIPT),
        ("l:m", UrlContentAction.COMMENTS),
    ],
)
def test_link_text_actions_enqueue_source_workflow(
    monkeypatch,
    callback_data: str,
    action: UrlContentAction,
) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id=f"callback-{action.value}",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data=callback_data,
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    edit_text = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit_text)
    source = UrlContent()

    asyncio.run(
        handle_link_callback(
            callback,
            Downloads(),  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
            source,
        )
    )

    assert source.calls[0][0:2] == (action, "https://example.com/video")
    assert source.calls[0][2]["idempotency_key"] == (f"telegram:100:10:source:{action.value}")
    rendered = edit_text.await_args.args[0]
    assert "ID" not in rendered
    assert "пришлю" in rendered.lower()


def test_video_choice_opens_quality_menu_before_download(monkeypatch) -> None:
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Что сделать?",
    )
    callback = CallbackQuery(
        id="callback-1",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:v",
    )
    answer = AsyncMock()
    edit_text = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", edit_text)
    downloads = Downloads()

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    assert not downloads.calls
    keyboard = edit_text.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][1].callback_data == "l:v:720"


def test_video_quality_opens_full_or_trim_choice(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Качество?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-quality",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:v:720",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    edit_text = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit_text)
    downloads = Downloads()

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    assert not downloads.calls
    keyboard = edit_text.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].callback_data == "l:v:720:f"
    assert keyboard.inline_keyboard[1][0].callback_data == "l:v:720:t"


def test_audio_quality_opens_full_or_trim_choice(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Качество?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-audio-quality",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:a:192",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    edit_text = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit_text)
    downloads = Downloads()

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            UserId(42),
            ChatId(100),
            UrlTrimSessions(),
        )
    )

    assert not downloads.calls
    keyboard = edit_text.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].callback_data == "l:a:192:f"
    assert keyboard.inline_keyboard[1][0].callback_data == "l:a:192:t"


def test_video_trim_collects_times_and_enqueues_range(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Как скачать?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-trim",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:v:720:t",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    monkeypatch.setattr(Message, "edit_text", AsyncMock())
    sessions = UrlTrimSessions()
    downloads = Downloads()
    user_id = UserId(42)
    chat_id = ChatId(100)

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            user_id,
            chat_id,
            sessions,
        )
    )
    first = SimpleNamespace(text="1:05", answer=AsyncMock())
    second_progress = SimpleNamespace(edit_text=AsyncMock())
    second = SimpleNamespace(text="1:25", answer=AsyncMock(return_value=second_progress))

    assert asyncio.run(
        handle_trim_time(first, downloads, sessions, user_id, chat_id)  # type: ignore[arg-type]
    )
    assert asyncio.run(
        handle_trim_time(second, downloads, sessions, user_id, chat_id)  # type: ignore[arg-type]
    )

    assert downloads.calls[0][0:2] == ("video", "https://example.com/video")
    kwargs = downloads.calls[0][2]
    assert kwargs["video_height"] == 720
    assert kwargs["time_range"].start_ms == 65_000  # type: ignore[union-attr]
    assert kwargs["time_range"].end_ms == 85_000  # type: ignore[union-attr]
    assert kwargs["idempotency_key"].endswith(":trim:65000:85000")  # type: ignore[union-attr]
    assert sessions.get(user_id, chat_id) is None


def test_audio_trim_collects_times_and_enqueues_range(monkeypatch) -> None:
    original = Message(
        message_id=10,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        text="https://example.com/video",
    )
    prompt = Message(
        message_id=11,
        date=datetime(2026, 9, 25, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=1, is_bot=True, first_name="Diva"),
        text="Как скачать?",
        reply_to_message=original,
    )
    callback = CallbackQuery(
        id="callback-audio-trim",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        message=prompt,
        data="l:a:192:t",
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    monkeypatch.setattr(Message, "edit_text", AsyncMock())
    sessions = UrlTrimSessions()
    downloads = Downloads()
    user_id = UserId(42)
    chat_id = ChatId(100)

    asyncio.run(
        handle_link_callback(
            callback,
            downloads,  # type: ignore[arg-type]
            user_id,
            chat_id,
            sessions,
        )
    )
    first = SimpleNamespace(text="0:12", answer=AsyncMock())
    progress = SimpleNamespace(edit_text=AsyncMock())
    second = SimpleNamespace(text="1:03", answer=AsyncMock(return_value=progress))
    asyncio.run(handle_trim_time(first, downloads, sessions, user_id, chat_id))  # type: ignore[arg-type]
    asyncio.run(handle_trim_time(second, downloads, sessions, user_id, chat_id))  # type: ignore[arg-type]

    module, _, kwargs = downloads.calls[0]
    assert module == "audio"
    assert kwargs["audio_bitrate_kbps"] == 192
    assert kwargs["video_height"] is None
    assert kwargs["time_range"] == TimeRange(12_000, 63_000)
    assert kwargs["idempotency_key"].endswith(":trim:12000:63000")


def test_uploaded_media_trim_collects_exact_range_and_enqueues_action() -> None:
    sessions = MediaTrimSessions()
    actions = Actions()
    user_id = UserId(42)
    chat_id = ChatId(100)
    artifact_id = ArtifactId(UUID("00000000-0000-4000-8000-000000000008"))
    sessions.begin(
        user_id,
        chat_id,
        action=MediaAction.AUDIO_TRIM,
        artifact_id=artifact_id,
        source_message_id=55,
    )
    first = SimpleNamespace(text="0:12", answer=AsyncMock())
    second = SimpleNamespace(text="1:03", answer=AsyncMock())

    assert asyncio.run(
        handle_media_trim_time(first, actions, sessions, user_id, chat_id)  # type: ignore[arg-type]
    )
    assert asyncio.run(
        handle_media_trim_time(second, actions, sessions, user_id, chat_id)  # type: ignore[arg-type]
    )

    action, selected_artifact, kwargs = actions.calls[0]
    assert action is MediaAction.AUDIO_TRIM
    assert selected_artifact == artifact_id
    assert kwargs["time_range"] == TimeRange(12_000, 63_000)
    assert kwargs["idempotency_key"].endswith(":at:trim:12000:63000")
    assert sessions.get(user_id, chat_id) is None
    assert "начала работу" in second.answer.await_args.args[0]


def test_uploaded_media_trim_reprompts_for_invalid_ranges() -> None:
    sessions = MediaTrimSessions()
    actions = Actions()
    user_id = UserId(42)
    chat_id = ChatId(100)
    assert not asyncio.run(
        handle_media_trim_time(
            SimpleNamespace(text="10", answer=AsyncMock()),  # type: ignore[arg-type]
            actions,
            sessions,
            user_id,
            chat_id,
        )
    )
    sessions.begin(
        user_id,
        chat_id,
        action=MediaAction.VIDEO_TRIM,
        artifact_id=ArtifactId(UUID("00000000-0000-4000-8000-000000000008")),
        source_message_id=55,
    )
    invalid = SimpleNamespace(text="позже", answer=AsyncMock())
    start = SimpleNamespace(text="10", answer=AsyncMock())
    before_start = SimpleNamespace(text="9", answer=AsyncMock())
    too_long = SimpleNamespace(text="3:00:11", answer=AsyncMock())

    for message in (invalid, start, before_start, too_long):
        assert asyncio.run(
            handle_media_trim_time(message, actions, sessions, user_id, chat_id)  # type: ignore[arg-type]
        )

    assert not actions.calls
    assert "формат" in invalid.answer.await_args.args[0]
    assert "позже" in before_start.answer.await_args.args[0]
    assert "2 часов" in too_long.answer.await_args.args[0]
    assert sessions.get(user_id, chat_id) is not None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("125", 125_000), ("2:05", 125_000), ("1:30:45", 5_445_000)],
)
def test_parse_time_input_accepts_supported_formats(raw: str, expected: int) -> None:
    assert parse_time_input(raw) == expected


@pytest.mark.parametrize("raw", ["", "1:60", "1:70:00", "later"])
def test_parse_time_input_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ValidationError):
        parse_time_input(raw)


def test_trim_session_expires_and_is_bounded() -> None:
    now = [10.0]
    sessions = UrlTrimSessions(ttl_seconds=5, max_sessions=1, monotonic=lambda: now[0])
    sessions.begin(
        UserId(1),
        ChatId(10),
        url="https://example.com/one",
        module="video",
        quality=480,
        source_message_id=1,
    )
    sessions.begin(
        UserId(2),
        ChatId(20),
        url="https://example.com/two",
        module="audio",
        quality=192,
        source_message_id=2,
    )
    assert sessions.get(UserId(1), ChatId(10)) is None
    assert sessions.get(UserId(2), ChatId(20)) is not None
    now[0] = 16.0
    assert sessions.get(UserId(2), ChatId(20)) is None


def test_video_delivery_keyboard_keeps_quality() -> None:
    keyboard = video_delivery_keyboard(1080)
    assert keyboard.inline_keyboard[0][0].callback_data == "l:v:1080:f"
    assert keyboard.inline_keyboard[1][0].callback_data == "l:v:1080:t"


def test_audio_delivery_keyboard_keeps_quality() -> None:
    keyboard = audio_delivery_keyboard(320)
    assert keyboard.inline_keyboard[0][0].callback_data == "l:a:320:f"
    assert keyboard.inline_keyboard[1][0].callback_data == "l:a:320:t"


def test_input_router_registers_link_command_text_and_callbacks() -> None:
    router = build_input_router(Downloads(), RussianPresenter())  # type: ignore[arg-type]

    assert router.name == "friendly_input"
    assert len(router.message.handlers) == 2
    assert len(router.callback_query.handlers) == 1
    assert link_actions_keyboard().inline_keyboard[-1][0].text == "❌ Отмена"
