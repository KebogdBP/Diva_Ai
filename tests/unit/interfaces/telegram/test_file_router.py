from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.application.file_intake import IntakePolicy
from diva.application.file_workflow import FileIntakeResult
from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, OperationId, UserId
from diva.interfaces.telegram.file_router import build_file_router, handle_file_upload
from diva.interfaces.telegram.presenters import RussianPresenter

OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))
POLICY = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"text/plain"}))


class Workflow:
    def __init__(self, *, duplicate: bool = False) -> None:
        self.duplicate = duplicate
        self.calls = []

    async def execute(self, source, **kwargs):
        self.calls.append((source, kwargs))
        return FileIntakeResult(
            OPERATION_ID,
            SimpleNamespace(filename="input.txt"),
            self.duplicate,
        )


class Actions:
    def available_actions(self, artifact):
        return ()


def message(uploaded=None):
    return SimpleNamespace(
        document=uploaded,
        video=None,
        audio=None,
        photo=None,
        message_id=77,
        answer=AsyncMock(),
    )


def test_upload_handler_maps_file_and_idempotency_to_workflow() -> None:
    for duplicate, expected in ((False, "получила и проверила"), (True, "уже получила")):
        uploaded = SimpleNamespace(file_id="id", file_name="input.txt", mime_type="text/plain")
        current_message = message(uploaded)
        workflow = Workflow(duplicate=duplicate)
        source = object()

        def factory(bot, file_id, filename, mime):
            return source

        asyncio.run(
            handle_file_upload(
                current_message,
                workflow,
                POLICY,
                SimpleNamespace(),
                factory,
                UserId(42),
                ChatId(-100),
                Actions(),
            )
        )

        assert workflow.calls[0][0] is source
        assert workflow.calls[0][1]["idempotency_key"] == "telegram:-100:77:file"
        assert expected in current_message.answer.await_args.args[0]


def test_upload_handler_accepts_video_fallback_name_and_rejects_empty_message() -> None:
    uploaded = SimpleNamespace(file_id="id", file_name=None, mime_type=None)
    current_message = message()
    current_message.video = uploaded
    captured = []

    def factory(bot, file_id, filename, mime):
        captured.append((file_id, filename, mime))
        return object()

    asyncio.run(
        handle_file_upload(
            current_message,
            Workflow(),
            POLICY,
            SimpleNamespace(),
            factory,
            UserId(42),
            ChatId(100),
            Actions(),
        )
    )
    assert captured == [("id", "telegram-file.bin", None)]

    with pytest.raises(ValidationError):
        asyncio.run(
            handle_file_upload(
                message(),
                Workflow(),
                POLICY,
                SimpleNamespace(),
                factory,
                UserId(42),
                ChatId(100),
                Actions(),
            )
        )


def test_upload_handler_selects_largest_telegram_photo() -> None:
    small = SimpleNamespace(file_id="small", file_unique_id="s", width=10, height=10, file_size=10)
    large = SimpleNamespace(
        file_id="large",
        file_unique_id="l",
        width=100,
        height=100,
        file_size=100,
    )
    current_message = message()
    current_message.photo = [small, large]
    captured = []

    def factory(bot, file_id, filename, mime):
        captured.append((file_id, filename, mime))
        return object()

    asyncio.run(
        handle_file_upload(
            current_message,
            Workflow(),
            POLICY,
            SimpleNamespace(),
            factory,
            UserId(42),
            ChatId(100),
            Actions(),
        )
    )

    assert captured == [("large", "telegram-image.jpg", "image/jpeg")]


def test_file_router_registers_one_guarded_handler() -> None:
    router = build_file_router(
        Workflow(),
        POLICY,
        SimpleNamespace(),
        RussianPresenter(),
        lambda bot, file_id, filename, mime: object(),
        Actions(),
    )
    assert router.name == "file_intake"
    assert len(router.message.handlers) == 1
