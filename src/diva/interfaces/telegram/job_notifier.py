"""Best-effort user notification for terminal background job failures."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from diva.core.errors import (
    LimitExceededError,
    MediaUnavailableError,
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
        if isinstance(error, MediaUnavailableError):
            reason = (
                "Материал недоступен на исходном сайте: возможно, он удалён, закрыт "
                "или заблокирован правообладателем 🚫"
            )
        elif isinstance(error, LimitExceededError):
            reason = "Файл оказался больше допустимого размера 📦"
        elif isinstance(error, (UnsupportedInputError, ValidationError)):
            reason = "Эту ссылку или формат я пока не умею обрабатывать 🙈"
        else:
            reason = "Мне не удалось обработать материал после нескольких попыток 😔"
        try:
            await self._bot.send_message(
                chat_id,
                f"⚠️ {reason}\nПопробуйте другую ссылку или файл, пожалуйста. "
                "Я буду готова попробовать снова 💜\nПроверить задачу: /status",
            )
        except TelegramAPIError:
            return
