from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.application.session_service import CancelOutcome, OperationSummary
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, OperationId, UserId
from diva.core.operations import OperationStatus
from diva.interfaces.telegram.callback_codec import (
    CallbackAction,
    OperationCallback,
    encode_callback,
)
from diva.interfaces.telegram.common_router import (
    build_common_router,
    handle_cancel,
    handle_help,
    handle_operation_callback,
    handle_start,
    handle_status,
)
from diva.interfaces.telegram.presenters import RussianPresenter

OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))


@dataclass
class FakeShell:
    started: list[tuple[UserId, ChatId]] = field(default_factory=list)
    cancellations: list[tuple[UserId, OperationId | None]] = field(default_factory=list)

    async def start(self, user_id: UserId, chat_id: ChatId) -> None:
        self.started.append((user_id, chat_id))

    async def enabled_capabilities(self) -> tuple[str, ...]:
        return ("video.trim",)

    async def status(self, user_id: UserId) -> OperationSummary | None:
        return OperationSummary(OPERATION_ID, "video.trim", OperationStatus.RUNNING)

    async def cancel(
        self,
        user_id: UserId,
        operation_id: OperationId | None = None,
    ) -> CancelOutcome:
        self.cancellations.append((user_id, operation_id))
        if len(self.cancellations) > 1:
            return CancelOutcome.ALREADY_FINISHED
        return CancelOutcome.CANCELLED


def _message() -> Any:
    return type(
        "FakeMessage",
        (),
        {"answer": AsyncMock(), "answer_sticker": AsyncMock()},
    )()


def _callback(data: str | None) -> Any:
    return type("FakeCallback", (), {"data": data, "answer": AsyncMock()})()


def test_command_handlers_only_map_transport_to_application_service() -> None:
    shell = FakeShell()
    presenter = RussianPresenter()
    user_id = UserId(42)
    chat_id = ChatId(100)
    messages = [_message() for _ in range(4)]

    asyncio.run(handle_start(messages[0], shell, presenter, user_id, chat_id))
    asyncio.run(handle_help(messages[1], shell, presenter))
    asyncio.run(handle_status(messages[2], shell, presenter, user_id))
    asyncio.run(handle_cancel(messages[3], shell, presenter, user_id))

    assert shell.started == [(user_id, chat_id)]
    assert shell.cancellations == [(user_id, None)]
    assert all(message.answer.await_count == 1 for message in messages)
    assert "Видео" in messages[1].answer.await_args.args[0]


def test_repeated_cancel_callback_does_not_request_a_second_transition() -> None:
    shell = FakeShell()
    presenter = RussianPresenter()
    user_id = UserId(42)
    encoded = encode_callback(OperationCallback(CallbackAction.CANCEL, OPERATION_ID))
    first = _callback(encoded)
    repeated = _callback(encoded)

    asyncio.run(handle_operation_callback(first, shell, presenter, user_id))
    asyncio.run(handle_operation_callback(repeated, shell, presenter, user_id))

    assert shell.cancellations == [(user_id, OPERATION_ID), (user_id, OPERATION_ID)]
    assert "отменила" in first.answer.await_args.args[0]
    assert "уже завершена" in repeated.answer.await_args.args[0]


def test_persona_sticker_accompanies_welcome_and_help() -> None:
    shell = FakeShell()
    presenter = RussianPresenter()
    welcome = _message()
    help_message = _message()

    asyncio.run(
        handle_start(
            welcome,
            shell,
            presenter,
            UserId(42),
            ChatId(100),
            "persona-file-id",
        )
    )
    asyncio.run(handle_help(help_message, shell, presenter, "persona-file-id"))

    welcome.answer_sticker.assert_awaited_once_with("persona-file-id")
    help_message.answer_sticker.assert_awaited_once_with("persona-file-id")
    welcome.answer.assert_awaited_once()
    help_message.answer.assert_awaited_once()


def test_callback_requires_data() -> None:
    with pytest.raises(ValidationError, match="no data"):
        asyncio.run(
            handle_operation_callback(
                _callback(None),
                FakeShell(),
                RussianPresenter(),
                UserId(42),
            )
        )


def test_router_registers_four_commands_callback_and_middleware() -> None:
    router = build_common_router(FakeShell(), RussianPresenter())

    assert router.name == "common"
    assert len(router.message.handlers) == 8
    assert len(router.callback_query.handlers) == 1
