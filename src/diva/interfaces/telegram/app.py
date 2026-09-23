"""Telegram process lifecycle."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from aiogram import Bot, Dispatcher


class BackgroundService(Protocol):
    async def run(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TelegramApplication:
    bot: Bot
    dispatcher: Dispatcher
    background_services: tuple[BackgroundService, ...] = ()

    async def run(self) -> None:
        """Poll until stopped and always release the HTTP session."""
        tasks = [asyncio.create_task(self.dispatcher.start_polling(self.bot))]
        tasks.extend(asyncio.create_task(service.run()) for service in self.background_services)
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.bot.session.close()
