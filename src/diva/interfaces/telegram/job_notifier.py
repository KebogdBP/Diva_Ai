"""Best-effort user notification for terminal background job failures."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from diva.core.errors import (
    LimitExceededError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.jobs import Job


class TelegramJobFailureNotifier:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def __call__(self, job: Job, error: BaseException) -> None:
        raw_chat_id = job.payload.get("chat_id")
        try:
            chat_id = int(raw_chat_id or "")
        except ValueError:
            return
        if chat_id == 0:
            return
        if isinstance(error, LimitExceededError):
            reason = "Файл оказался больше допустимого размера."
        elif isinstance(error, (UnsupportedInputError, ValidationError)):
            reason = "Эта ссылка или формат пока не поддерживается."
        else:
            reason = "Не удалось обработать материал после нескольких попыток."
        try:
            await self._bot.send_message(
                chat_id,
                f"⚠️ {reason}\nПопробуйте другую ссылку или файл. Проверить задачу: /status",
            )
        except TelegramAPIError:
            return
