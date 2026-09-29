"""Cross-cutting Telegram request context and safe error handling."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery, TelegramObject

from diva.core.errors import DivaError, ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.presenters import RussianPresenter

type TelegramHandler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]
type CorrelationIdFactory = Callable[[], UUID]
type MonotonicClock = Callable[[], float]


@dataclass(slots=True)
class _TokenBucket:
    tokens: float
    updated_at: float
    last_warning_at: float | None = None


class TelegramFloodProtectionMiddleware(BaseMiddleware):
    """Bound Telegram update bursts before they reach expensive handlers."""

    def __init__(
        self,
        *,
        user_rate_per_minute: int,
        user_burst: int,
        global_rate_per_minute: int,
        global_burst: int,
        max_tracked_users: int = 10_000,
        state_ttl_seconds: float = 15 * 60,
        warning_cooldown_seconds: float = 30,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        limits = (
            user_rate_per_minute,
            user_burst,
            global_rate_per_minute,
            global_burst,
            max_tracked_users,
            state_ttl_seconds,
            warning_cooldown_seconds,
        )
        if any(isinstance(value, bool) or value <= 0 for value in limits):
            raise ValueError("Telegram flood protection limits must be positive")
        self._user_rate = user_rate_per_minute / 60
        self._user_burst = user_burst
        self._global_rate = global_rate_per_minute / 60
        self._global_burst = global_burst
        self._max_tracked_users = max_tracked_users
        self._state_ttl_seconds = state_ttl_seconds
        self._warning_cooldown_seconds = warning_cooldown_seconds
        self._monotonic = monotonic
        now = monotonic()
        self._global = _TokenBucket(float(global_burst), now)
        self._users: OrderedDict[int, _TokenBucket] = OrderedDict()

    async def __call__(
        self,
        handler: TelegramHandler,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # Checkout confirmation must not be dropped after Telegram accepted a payment flow.
        if isinstance(event, PreCheckoutQuery):
            return await handler(event, data)
        now = self._monotonic()
        self._purge(now)
        user_id = _telegram_user_id(event)
        if user_id is not None:
            bucket = self._users.get(user_id)
            if bucket is None:
                self._make_room()
                bucket = _TokenBucket(float(self._user_burst), now)
                self._users[user_id] = bucket
            allowed = self._consume(
                bucket,
                rate_per_second=self._user_rate,
                burst=self._user_burst,
                now=now,
            )
            self._users.move_to_end(user_id)
            if not allowed:
                if bucket.last_warning_at is None or (
                    now - bucket.last_warning_at >= self._warning_cooldown_seconds
                ):
                    bucket.last_warning_at = now
                    await self._warn(event)
                return None
        if not self._consume(
            self._global,
            rate_per_second=self._global_rate,
            burst=self._global_burst,
            now=now,
        ):
            return None
        return await handler(event, data)

    @staticmethod
    def _consume(
        bucket: _TokenBucket,
        *,
        rate_per_second: float,
        burst: int,
        now: float,
    ) -> bool:
        elapsed = max(0.0, now - bucket.updated_at)
        bucket.tokens = min(float(burst), bucket.tokens + elapsed * rate_per_second)
        bucket.updated_at = now
        if bucket.tokens < 1:
            return False
        bucket.tokens -= 1
        return True

    def _purge(self, now: float) -> None:
        while self._users:
            _, bucket = next(iter(self._users.items()))
            if now - bucket.updated_at < self._state_ttl_seconds:
                break
            self._users.popitem(last=False)

    def _make_room(self) -> None:
        if len(self._users) < self._max_tracked_users:
            return
        self._users.popitem(last=False)

    @staticmethod
    async def _warn(event: TelegramObject) -> None:
        try:
            if isinstance(event, Message):
                await event.answer(
                    "⏳ Слишком много запросов. Подождите немного и попробуйте снова."
                )
            elif isinstance(event, CallbackQuery):
                await event.answer(
                    "Слишком много запросов. Попробуйте чуть позже.", show_alert=True
                )
        except TelegramAPIError:
            # A warning must never amplify an upstream Telegram outage or flood.
            return


def _telegram_user_id(event: TelegramObject) -> int | None:
    if isinstance(event, (Message, CallbackQuery, PreCheckoutQuery)):
        return None if event.from_user is None else event.from_user.id
    return None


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
