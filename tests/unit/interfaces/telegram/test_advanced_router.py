# ruff: noqa: RUF001
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, OperationId, UserId
from diva.intelligence.durable_advanced import AdvancedActionResult, AdvancedTask
from diva.interfaces.telegram import advanced_router
from diva.interfaces.telegram.advanced_router import (
    ImagePromptSessions,
    PendingCommentsQuestionFilter,
    PendingImagePromptFilter,
    build_advanced_router,
    handle_advanced,
    handle_advanced_callback,
    handle_pending_comments_question,
    handle_pending_image_prompt,
)
from diva.interfaces.telegram.callback_codec import AdvancedCallback, encode_advanced_callback
from diva.interfaces.telegram.conversation_sessions import (
    AIConversationSessions,
    ConversationKind,
)
from diva.interfaces.telegram.presenters import RussianPresenter

ARTIFACT_1 = ArtifactId(UUID("10000000-0000-4000-8000-000000000001"))
ARTIFACT_2 = ArtifactId(UUID("10000000-0000-4000-8000-000000000002"))
OPERATION = OperationId(UUID("20000000-0000-4000-8000-000000000001"))


@dataclass
class Gateway:
    calls: list[tuple[AdvancedTask, tuple[ArtifactId, ...], str]] = field(default_factory=list)

    async def enqueue(self, task, artifact_ids, argument, **kwargs):
        self.calls.append((task, artifact_ids, argument))
        return AdvancedActionResult(OPERATION, False, True)


def message(text: str) -> Any:
    return type(
        "Message",
        (),
        {
            "text": text,
            "message_id": 7,
            "answer": AsyncMock(),
            "answer_sticker": AsyncMock(),
        },
    )()


@pytest.mark.parametrize(
    ("command", "text", "task", "ids", "argument"),
    [
        ("ocr", f"/ocr {ARTIFACT_1}", AdvancedTask.OCR, (ARTIFACT_1,), ""),
        (
            "doccompare",
            f"/doccompare {ARTIFACT_1} {ARTIFACT_2}",
            AdvancedTask.COMPARE,
            (ARTIFACT_1, ARTIFACT_2),
            "",
        ),
        (
            "docextract",
            f"/docextract {ARTIFACT_1} number,date",
            AdvancedTask.EXTRACT,
            (ARTIFACT_1,),
            "number,date",
        ),
        (
            "aigenerate",
            "/aigenerate a blue geometric bird",
            AdvancedTask.GENERATE,
            (),
            "a blue geometric bird",
        ),
    ],
)
def test_advanced_commands_map_to_gateway(command, text, task, ids, argument) -> None:
    gateway = Gateway()
    item = message(text)

    asyncio.run(handle_advanced(item, gateway, UserId(42), ChatId(100), command))

    assert gateway.calls == [(task, ids, argument)]
    assert "начала работу" in item.answer.await_args.args[0]
    assert "ID" not in item.answer.await_args.args[0]


def test_advanced_command_rejects_missing_arguments() -> None:
    with pytest.raises(ValidationError, match="Сначала"):
        asyncio.run(
            handle_advanced(
                message("/docextract"),
                Gateway(),
                UserId(42),
                ChatId(100),
                "docextract",
            )
        )


def test_advanced_router_registers_commands_and_pending_prompt() -> None:
    router = build_advanced_router(Gateway(), RussianPresenter())
    assert router.name == "advanced"
    assert len(router.message.handlers) == 10


def test_bare_aigenerate_starts_friendly_prompt_session() -> None:
    gateway = Gateway()
    sessions = ImagePromptSessions()
    item = message("/aigenerate")

    asyncio.run(
        handle_advanced(
            item,
            gateway,
            UserId(42),
            ChatId(100),
            "aigenerate",
            sessions,
        )
    )

    assert gateway.calls == []
    assert sessions.pending(UserId(42), ChatId(100))
    assert "Опишите его следующим сообщением" in item.answer.await_args.args[0]
    item.answer_sticker.assert_not_awaited()
    assert item.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].text == "❌ Отмена"


def test_pending_prompt_enqueues_generation_and_is_consumed() -> None:
    gateway = Gateway()
    sessions = ImagePromptSessions()
    sessions.begin(UserId(42), ChatId(100))
    item = message("Уютный домик у озера")

    asyncio.run(
        handle_pending_image_prompt(
            item,
            gateway,
            sessions,
            UserId(42),
            ChatId(100),
        )
    )

    assert gateway.calls == [(AdvancedTask.GENERATE, (), "Уютный домик у озера")]
    assert not sessions.pending(UserId(42), ChatId(100))
    assert "описание получила" in item.answer.await_args.args[0]
    assert "ID" not in item.answer.await_args.args[0]


def test_pending_prompt_filter_awaits_session_and_ignores_commands() -> None:
    sessions = ImagePromptSessions()
    sessions.begin(UserId(42), ChatId(100))
    filter_ = PendingImagePromptFilter(sessions)

    accepted = asyncio.run(filter_(message("Нарисуй маяк"), UserId(42), ChatId(100)))
    command = asyncio.run(filter_(message("/help"), UserId(42), ChatId(100)))

    assert accepted is True
    assert command is False


def test_image_prompt_session_expires() -> None:
    now = [10.0]
    sessions = ImagePromptSessions(ttl_seconds=5, monotonic=lambda: now[0])
    sessions.begin(UserId(42), ChatId(100))

    now[0] = 15.0

    assert not sessions.pending(UserId(42), ChatId(100))


def test_generate_prompt_cancel_clears_session(monkeypatch) -> None:
    monkeypatch.setattr(advanced_router, "Message", type("TelegramMessage", (), {}))
    sessions = ImagePromptSessions()
    sessions.begin(UserId(42), ChatId(100))
    telegram_message = advanced_router.Message()
    telegram_message.edit_text = AsyncMock()
    callback = type(
        "Callback",
        (),
        {
            "data": "a:generate:cancel",
            "answer": AsyncMock(),
            "message": telegram_message,
        },
    )()

    asyncio.run(
        handle_advanced_callback(
            callback,  # type: ignore[arg-type]
            Gateway(),
            UserId(42),
            ChatId(100),
            sessions,
        )
    )

    assert not sessions.pending(UserId(42), ChatId(100))
    callback.answer.assert_awaited_once()
    telegram_message.edit_text.assert_awaited_once()


@pytest.mark.parametrize(
    ("task", "expected_argument"),
    [
        (AdvancedTask.OCR, ""),
        (
            AdvancedTask.STYLE,
            "Создай выразительную художественную версию, сохрани главный объект и композицию",
        ),
    ],
)
def test_advanced_callback_enqueues_button_action(monkeypatch, task, expected_argument) -> None:
    monkeypatch.setattr(advanced_router, "Message", type("TelegramMessage", (), {}))
    gateway = Gateway()
    telegram_message = advanced_router.Message()
    telegram_message.answer = AsyncMock()
    callback = type(
        "Callback",
        (),
        {
            "id": "callback-1",
            "data": encode_advanced_callback(AdvancedCallback(task, ARTIFACT_1)),
            "answer": AsyncMock(),
            "message": telegram_message,
        },
    )()

    asyncio.run(
        handle_advanced_callback(callback, gateway, UserId(42), ChatId(100))  # type: ignore[arg-type]
    )

    assert gateway.calls == [(task, (ARTIFACT_1,), expected_argument)]
    callback.answer.assert_awaited_once()
    telegram_message.answer.assert_awaited_once()


def test_advanced_callback_rejects_missing_data_and_non_button_task() -> None:
    with pytest.raises(ValidationError):
        asyncio.run(
            handle_advanced_callback(  # type: ignore[arg-type]
                type("Callback", (), {"data": None})(),
                Gateway(),
                UserId(42),
                ChatId(100),
            )
        )
    callback = type(
        "Callback",
        (),
        {"data": encode_advanced_callback(AdvancedCallback(AdvancedTask.GENERATE, ARTIFACT_1))},
    )()
    with pytest.raises(ValidationError, match="дополнительного описания"):
        asyncio.run(
            handle_advanced_callback(
                callback,
                Gateway(),
                UserId(42),
                ChatId(100),  # type: ignore[arg-type]
            )
        )


def test_comments_question_button_starts_persistent_conversation(monkeypatch) -> None:
    monkeypatch.setattr(advanced_router, "Message", type("TelegramMessage", (), {}))
    gateway = Gateway()
    sessions = AIConversationSessions()
    telegram_message = advanced_router.Message()
    telegram_message.answer = AsyncMock()
    callback = type(
        "Callback",
        (),
        {
            "id": "callback-comments",
            "data": encode_advanced_callback(
                AdvancedCallback(AdvancedTask.COMMENTS_ANSWER, ARTIFACT_1)
            ),
            "answer": AsyncMock(),
            "message": telegram_message,
        },
    )()

    asyncio.run(
        handle_advanced_callback(
            callback,  # type: ignore[arg-type]
            gateway,
            UserId(42),
            ChatId(100),
            conversation_sessions=sessions,
        )
    )

    context = sessions.get(UserId(42), ChatId(100), ConversationKind.COMMENTS)
    assert context is not None and context.subject_id == ARTIFACT_1.value
    assert gateway.calls == []
    assert "15 минут" in telegram_message.answer.await_args.args[0]


def test_comments_questions_keep_context_and_ignore_links() -> None:
    sessions = AIConversationSessions()
    sessions.begin(
        UserId(42),
        ChatId(100),
        ConversationKind.COMMENTS,
        ARTIFACT_1.value,
    )
    gateway = Gateway()
    item = message("Что людям понравилось?")

    asyncio.run(
        handle_pending_comments_question(
            item,
            gateway,
            sessions,
            UserId(42),
            ChatId(100),
        )
    )

    assert gateway.calls == [
        (AdvancedTask.COMMENTS_ANSWER, (ARTIFACT_1,), "Что людям понравилось?")
    ]
    assert sessions.get(UserId(42), ChatId(100), ConversationKind.COMMENTS) is not None
    filter_ = PendingCommentsQuestionFilter(sessions)
    assert not asyncio.run(
        filter_(message("https://youtube.com/watch?v=x"), UserId(42), ChatId(100))
    )
