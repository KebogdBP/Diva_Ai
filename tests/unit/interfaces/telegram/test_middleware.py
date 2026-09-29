from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    TelegramFloodProtectionMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter

CORRELATION_ID = UUID("10000000-0000-4000-8000-000000000001")


def _message(*, with_user: bool = True, user_id: int = 42) -> Message:
    return Message(
        message_id=1,
        date=datetime(2026, 9, 23, tzinfo=UTC),
        chat=Chat(id=100, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Igor") if with_user else None,
        text="/start",
    )


def test_correlation_and_user_context_are_injected() -> None:
    received: dict[str, Any] = {}

    async def terminal(event: object, data: dict[str, Any]) -> str:
        received.update(data)
        return "ok"

    async def run() -> object:
        correlation = CorrelationMiddleware(lambda: CORRELATION_ID)
        context = UserContextMiddleware()

        async def with_context(event: object, data: dict[str, Any]) -> object:
            return await context(terminal, event, data)  # type: ignore[arg-type]

        return await correlation(with_context, _message(), {})  # type: ignore[arg-type]

    assert asyncio.run(run()) == "ok"
    assert received["correlation_id"] == str(CORRELATION_ID)
    assert received["user_id"] == UserId(42)
    assert received["chat_id"] == ChatId(100)


def test_user_context_rejects_senderless_message() -> None:
    async def terminal(event: object, data: dict[str, Any]) -> None:
        raise AssertionError("must not be called")

    middleware = UserContextMiddleware()
    try:
        asyncio.run(middleware(terminal, _message(with_user=False), {}))  # type: ignore[arg-type]
    except ValidationError as error:
        assert "no Telegram user" in str(error)
    else:
        raise AssertionError("ValidationError was not raised")


def test_callback_context_injects_user_without_message() -> None:
    received: dict[str, Any] = {}
    callback = CallbackQuery(
        id="one",
        from_user=User(id=42, is_bot=False, first_name="Igor"),
        chat_instance="instance",
        data="d:1:c:value",
    )

    async def terminal(event: object, data: dict[str, Any]) -> None:
        received.update(data)

    asyncio.run(UserContextMiddleware()(terminal, callback, {}))  # type: ignore[arg-type]
    assert received == {"user_id": UserId(42)}


def test_error_boundary_maps_known_and_unknown_errors(monkeypatch: Any) -> None:
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    logger = Mock()
    middleware = ErrorBoundaryMiddleware(
        RussianPresenter(),
        logger=logger,
        correlation_factory=lambda: CORRELATION_ID,
    )

    async def known(event: object, data: dict[str, Any]) -> None:
        raise ValidationError("private detail")

    async def unknown(event: object, data: dict[str, Any]) -> None:
        raise RuntimeError("private failure")

    asyncio.run(middleware(known, _message(), {}))  # type: ignore[arg-type]
    known_text = answer.await_args.args[0]
    asyncio.run(middleware(unknown, _message(), {}))  # type: ignore[arg-type]
    unknown_text = answer.await_args.args[0]

    assert "private detail" not in known_text
    assert str(CORRELATION_ID) not in unknown_text
    assert "диагностики" in unknown_text
    logger.error.assert_called_once()
    assert "private failure" not in str(logger.error.call_args)


def test_flood_protection_limits_user_burst_and_recovers(monkeypatch: Any) -> None:
    now = [0.0]
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    middleware = TelegramFloodProtectionMiddleware(
        user_rate_per_minute=60,
        user_burst=2,
        global_rate_per_minute=600,
        global_burst=10,
        warning_cooldown_seconds=30,
        monotonic=lambda: now[0],
    )
    handler = AsyncMock(return_value="ok")
    message = _message()

    assert asyncio.run(middleware(handler, message, {})) == "ok"  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, message, {})) == "ok"  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, message, {})) is None  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, message, {})) is None  # type: ignore[arg-type]
    assert handler.await_count == 2
    assert answer.await_count == 1

    now[0] = 1.0
    assert asyncio.run(middleware(handler, message, {})) == "ok"  # type: ignore[arg-type]


def test_flood_protection_drops_global_flood_silently(monkeypatch: Any) -> None:
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    middleware = TelegramFloodProtectionMiddleware(
        user_rate_per_minute=600,
        user_burst=10,
        global_rate_per_minute=60,
        global_burst=1,
        monotonic=lambda: 0.0,
    )
    handler = AsyncMock(return_value="ok")

    assert asyncio.run(middleware(handler, _message(), {})) == "ok"  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, _message(), {})) is None  # type: ignore[arg-type]
    answer.assert_not_awaited()


def test_user_flood_cannot_exhaust_global_bucket(monkeypatch: Any) -> None:
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    middleware = TelegramFloodProtectionMiddleware(
        user_rate_per_minute=60,
        user_burst=1,
        global_rate_per_minute=60,
        global_burst=2,
        monotonic=lambda: 0.0,
    )
    handler = AsyncMock(return_value="ok")

    assert asyncio.run(middleware(handler, _message(user_id=1), {})) == "ok"  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, _message(user_id=1), {})) is None  # type: ignore[arg-type]
    assert asyncio.run(middleware(handler, _message(user_id=2), {})) == "ok"  # type: ignore[arg-type]
    assert handler.await_count == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"user_rate_per_minute": 0},
        {"user_burst": 0},
        {"global_rate_per_minute": 0},
        {"global_burst": 0},
        {"max_tracked_users": 0},
    ],
)
def test_flood_protection_validates_limits(kwargs: dict[str, int]) -> None:
    limits = {
        "user_rate_per_minute": 60,
        "user_burst": 10,
        "global_rate_per_minute": 1_200,
        "global_burst": 100,
        **kwargs,
    }
    with pytest.raises(ValueError, match="positive"):
        TelegramFloodProtectionMiddleware(**limits)
