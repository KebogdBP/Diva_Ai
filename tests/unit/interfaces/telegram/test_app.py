from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from diva.interfaces.telegram.app import TelegramApplication


def test_polling_lifecycle_always_closes_bot_session() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    dispatcher = Mock()
    dispatcher.start_polling = AsyncMock()
    application = TelegramApplication(bot, dispatcher)

    asyncio.run(application.run())

    dispatcher.start_polling.assert_awaited_once_with(bot)
    bot.session.close.assert_awaited_once()


def test_polling_failure_still_closes_bot_session() -> None:
    bot = Mock()
    bot.session.close = AsyncMock()
    dispatcher = Mock()
    dispatcher.start_polling = AsyncMock(side_effect=RuntimeError("polling failed"))
    application = TelegramApplication(bot, dispatcher)

    with pytest.raises(RuntimeError, match="polling failed"):
        asyncio.run(application.run())

    bot.session.close.assert_awaited_once()
