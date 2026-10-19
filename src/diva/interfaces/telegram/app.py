# ruff: noqa: RUF001
"""Telegram process lifecycle."""

from __future__ import annotations

import asyncio
import logging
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

logger = logging.getLogger(__name__)


class BackgroundService(Protocol):
    async def run(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TelegramApplication:
    bot: Bot
    dispatcher: Dispatcher
    background_services: tuple[BackgroundService, ...] = ()
    update_concurrency_limit: int = 32
    health_check_interval_seconds: float = 60
    health_check_failure_limit: int = 3

    def __post_init__(self) -> None:
        if self.update_concurrency_limit <= 0:
            raise ValueError("Telegram update concurrency limit must be positive")
        if self.health_check_interval_seconds <= 0:
            raise ValueError("Telegram health check interval must be positive")
        if self.health_check_failure_limit <= 0:
            raise ValueError("Telegram health check failure limit must be positive")

    async def _monitor_telegram_health(self) -> None:
        """Fail a silent polling process when its Telegram session stops working."""
        consecutive_failures = 0
        while True:
            await asyncio.sleep(self.health_check_interval_seconds)
            try:
                await self.bot.get_me()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                consecutive_failures += 1
                logger.warning(
                    "Telegram health check failed; attempt=%s limit=%s error_type=%s",
                    consecutive_failures,
                    self.health_check_failure_limit,
                    type(error).__name__,
                )
                if consecutive_failures >= self.health_check_failure_limit:
                    raise RuntimeError(
                        "Telegram health check failed after "
                        f"{consecutive_failures} consecutive attempts"
                    ) from error
            else:
                consecutive_failures = 0

    async def run(self) -> None:
        """Poll until stopped and always release the HTTP session."""
        tasks: list[asyncio.Task[None]] = []
        try:
            await self.bot.set_my_commands(_BOT_COMMANDS)
            tasks.append(
                asyncio.create_task(
                    self.dispatcher.start_polling(
                        self.bot,
                        allowed_updates=self.dispatcher.resolve_used_update_types(),
                        tasks_concurrency_limit=self.update_concurrency_limit,
                    )
                )
            )
            tasks.extend(asyncio.create_task(service.run()) for service in self.background_services)
            tasks.append(asyncio.create_task(self._monitor_telegram_health()))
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
