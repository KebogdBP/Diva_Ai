from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from diva.interfaces.telegram.app import TelegramApplication


def test_polling_lifecycle_always_closes_bot_session() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    bot.set_my_commands = AsyncMock()
    dispatcher = Mock()
    dispatcher.start_polling = AsyncMock()
    dispatcher.resolve_used_update_types.return_value = ["message"]
    application = TelegramApplication(bot, dispatcher)

    asyncio.run(application.run())

    dispatcher.start_polling.assert_awaited_once_with(
        bot,
        allowed_updates=["message"],
        tasks_concurrency_limit=32,
    )
    bot.set_my_commands.assert_awaited_once()
    commands = bot.set_my_commands.await_args.args[0]
    assert any(command.command == "link" for command in commands)
    assert any(command.command == "diva" for command in commands)
    bot.session.close.assert_awaited_once()


def test_polling_failure_still_closes_bot_session() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    bot.set_my_commands = AsyncMock()
    dispatcher = Mock()
    dispatcher.start_polling = AsyncMock(side_effect=RuntimeError("polling failed"))
    dispatcher.resolve_used_update_types.return_value = ["message"]
    application = TelegramApplication(bot, dispatcher)

    with pytest.raises(RuntimeError, match="polling failed"):
        asyncio.run(application.run())

    bot.session.close.assert_awaited_once()


def test_background_failure_stops_polling_and_closes_session() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    bot.set_my_commands = AsyncMock()
    polling_cancelled = False

    async def polling(current_bot: object, **kwargs: object) -> None:
        nonlocal polling_cancelled
        try:
            await asyncio.Event().wait()
        finally:
            polling_cancelled = True

    class FailingBackground:
        async def run(self) -> None:
            raise RuntimeError("cleanup failed")

    dispatcher = Mock()
    dispatcher.start_polling = polling
    dispatcher.resolve_used_update_types.return_value = ["message"]
    application = TelegramApplication(bot, dispatcher, (FailingBackground(),))

    with pytest.raises(RuntimeError, match="cleanup failed"):
        asyncio.run(application.run())

    assert polling_cancelled
    bot.session.close.assert_awaited_once()


def test_external_cancellation_stops_all_lifecycle_tasks() -> None:
    async def scenario() -> tuple[bool, bool]:
        bot = Mock()
        bot.session.close = AsyncMock()
        bot.set_my_commands = AsyncMock()
        polling_stopped = False
        background_stopped = False

        async def polling(current_bot: object, **kwargs: object) -> None:
            nonlocal polling_stopped
            try:
                await asyncio.Event().wait()
            finally:
                polling_stopped = True

        class Background:
            async def run(self) -> None:
                nonlocal background_stopped
                try:
                    await asyncio.Event().wait()
                finally:
                    background_stopped = True

        dispatcher = Mock()
        dispatcher.start_polling = polling
        dispatcher.resolve_used_update_types.return_value = ["message"]
        application = TelegramApplication(bot, dispatcher, (Background(),))
        task = asyncio.create_task(application.run())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        bot.session.close.assert_awaited_once()
        return polling_stopped, background_stopped

    assert asyncio.run(scenario()) == (True, True)


def test_health_check_failure_stops_silent_polling() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    bot.set_my_commands = AsyncMock()
    bot.get_me = AsyncMock(side_effect=RuntimeError("AUTH_KEY_DUPLICATED"))
    polling_cancelled = False

    async def polling(current_bot: object, **kwargs: object) -> None:
        nonlocal polling_cancelled
        try:
            await asyncio.Event().wait()
        finally:
            polling_cancelled = True

    dispatcher = Mock()
    dispatcher.start_polling = polling
    dispatcher.resolve_used_update_types.return_value = ["message"]
    application = TelegramApplication(
        bot,
        dispatcher,
        health_check_interval_seconds=0.001,
        health_check_failure_limit=2,
    )

    with pytest.raises(RuntimeError, match="2 consecutive attempts"):
        asyncio.run(application.run())

    assert polling_cancelled
    assert bot.get_me.await_count == 2
    bot.session.close.assert_awaited_once()


def test_application_rejects_invalid_update_concurrency() -> None:
    with pytest.raises(ValueError, match="concurrency"):
        TelegramApplication(Mock(), Mock(), update_concurrency_limit=0)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"health_check_interval_seconds": 0}, "interval"),
        ({"health_check_failure_limit": 0}, "failure limit"),
    ],
)
def test_application_rejects_invalid_health_check_settings(
    kwargs: dict[str, int], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        TelegramApplication(Mock(), Mock(), **kwargs)  # type: ignore[arg-type]
