from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

from aiogram.types import CallbackQuery, Chat, Message, User

from diva.application.media_actions import MediaActionResult
from diva.core.identifiers import ChatId, OperationId, UserId
from diva.interfaces.telegram.input_router import (
    audio_quality_keyboard,
    build_input_router,
    extract_first_url,
    handle_friendly_text,
    handle_link_callback,
    link_actions_keyboard,
    video_quality_keyboard,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class Downloads:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    async def execute(self, module: str, url: str, **kwargs):
        self.calls.append((module, url, kwargs))
        return MediaActionResult(
            OperationId(UUID("00000000-0000-4000-8000-000000000004")),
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
        "🎧 MP3 — выбрать качество",
    ]


def test_unknown_text_always_gets_a_helpful_answer() -> None:
    message = SimpleNamespace(text="Что ты умеешь?", reply=AsyncMock(), answer=AsyncMock())

    asyncio.run(handle_friendly_text(message, RussianPresenter()))  # type: ignore[arg-type]

    message.answer.assert_awaited_once()
    assert "ссылку" in message.answer.await_args.args[0]


def test_url_extraction_rejects_credentials_and_trims_punctuation() -> None:
    assert extract_first_url("https://example.com/video).") == "https://example.com/video"
    assert extract_first_url("https://user:pass@example.com/video") is None
    assert extract_first_url("просто текст") is None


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
        data="l:a:192",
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
        )
    )

    assert downloads.calls[0][0:2] == ("audio", "https://example.com/video")
    assert downloads.calls[0][2]["audio_bitrate_kbps"] == 192
    assert downloads.calls[0][2]["idempotency_key"] == "telegram:100:10:audio.download:192"
    edit_reply_markup.assert_awaited_once_with(reply_markup=None)


def test_quality_keyboards_offer_video_resolution_and_audio_bitrate() -> None:
    assert [button.text for button in video_quality_keyboard().inline_keyboard[0]] == [
        "📱 480p",
        "📺 720p",
        "🖥 1080p",
    ]
    assert [button.text for row in audio_quality_keyboard().inline_keyboard for button in row][
        :3
    ] == ["🎵 MP3 128", "🎵 MP3 192", "💿 MP3 320"]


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
        )
    )

    assert not downloads.calls
    keyboard = edit_text.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][1].callback_data == "l:v:720"


def test_input_router_registers_text_and_link_callbacks() -> None:
    router = build_input_router(Downloads(), RussianPresenter())  # type: ignore[arg-type]

    assert router.name == "friendly_input"
    assert len(router.message.handlers) == 1
    assert len(router.callback_query.handlers) == 1
    assert link_actions_keyboard().inline_keyboard[-1][0].text == "❌ Отмена"
