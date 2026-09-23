"""Telegram process lifecycle."""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot, Dispatcher


@dataclass(frozen=True, slots=True)
class TelegramApplication:
    bot: Bot
    dispatcher: Dispatcher

    async def run(self) -> None:
        """Poll until stopped and always release the HTTP session."""
        try:
            await self.dispatcher.start_polling(self.bot)
        finally:
            await self.bot.session.close()
