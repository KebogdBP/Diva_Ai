"""Cross-cutting Telegram request context and safe error handling."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery, TelegramObject

from diva.core.errors import DivaError, ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.presenters import RussianPresenter

type TelegramHandler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]
type CorrelationIdFactory = Callable[[], UUID]


class CorrelationMiddleware(BaseMiddleware):
    def __init__(self, factory: CorrelationIdFactory = uuid4) -> None:
        self._factory = factory

    async def __call__(
        self,
        handler: TelegramHandler,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["correlation_id"] = str(self._factory())
        return await handler(event, data)


class UserContextMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: TelegramHandler,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message):
            if event.from_user is None:
                raise ValidationError("message has no Telegram user")
            data["user_id"] = UserId(event.from_user.id)
            data["chat_id"] = ChatId(event.chat.id)
        elif isinstance(event, CallbackQuery):
            data["user_id"] = UserId(event.from_user.id)
            if isinstance(event.message, Message):
                data["chat_id"] = ChatId(event.message.chat.id)
        elif isinstance(event, PreCheckoutQuery):
            data["user_id"] = UserId(event.from_user.id)
        return await handler(event, data)


class ErrorBoundaryMiddleware(BaseMiddleware):
    def __init__(
        self,
        presenter: RussianPresenter,
        *,
        logger: logging.Logger | None = None,
        correlation_factory: CorrelationIdFactory = uuid4,
    ) -> None:
        self._presenter = presenter
        self._logger = logger or logging.getLogger(__name__)
        self._correlation_factory = correlation_factory

    async def __call__(
        self,
        handler: TelegramHandler,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        try:
            return await handler(event, data)
        except DivaError as error:
            await self._answer(event, self._presenter.error(error))
        except Exception as error:
            correlation_id = str(data.get("correlation_id") or self._correlation_factory())
            self._logger.error(
                "Unhandled Telegram update; error_type=%s",
                type(error).__name__,
                extra={"correlation_id": correlation_id},
            )
            await self._answer(event, self._presenter.unexpected_error(correlation_id))
        return None

    @staticmethod
    async def _answer(event: TelegramObject, text: str) -> None:
        if isinstance(event, Message):
            await event.answer(text)
        elif isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)
        elif isinstance(event, PreCheckoutQuery):
            await event.answer(ok=False, error_message=text[:200])
