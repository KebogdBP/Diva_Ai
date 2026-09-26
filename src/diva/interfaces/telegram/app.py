# ruff: noqa: RUF001
"""Telegram process lifecycle."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

_BOT_COMMANDS = [
    BotCommand(command="start", description="💜 Познакомиться с Diva"),
    BotCommand(command="link", description="🔗 Отправить ссылку Diva"),
    BotCommand(command="diva", description="💬 Поговорить с Diva"),
    BotCommand(command="newchat", description="🧹 Начать новый разговор"),
    BotCommand(command="endchat", description="✅ Завершить разговор"),
    BotCommand(command="help", description="ℹ️ Узнать, что умеет Diva"),
    BotCommand(command="status", description="📊 Проверить текущую задачу"),
    BotCommand(command="cancel", description="❌ Отменить текущую задачу"),
    BotCommand(command="video", description="🎬 Возможности для видео"),
    BotCommand(command="audio", description="🎧 Возможности для аудио"),
    BotCommand(command="image", description="🖼 Возможности для изображений"),
    BotCommand(command="document", description="📄 Возможности для документов"),
    BotCommand(command="aigenerate", description="✨ Создать AI-изображение"),
]


class BackgroundService(Protocol):
    async def run(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TelegramApplication:
    bot: Bot
    dispatcher: Dispatcher
    background_services: tuple[BackgroundService, ...] = ()

    async def run(self) -> None:
        """Poll until stopped and always release the HTTP session."""
        tasks: list[asyncio.Task[None]] = []
        try:
            await self.bot.set_my_commands(_BOT_COMMANDS)
            tasks.append(asyncio.create_task(self.dispatcher.start_polling(self.bot)))
            tasks.extend(asyncio.create_task(service.run()) for service in self.background_services)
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
