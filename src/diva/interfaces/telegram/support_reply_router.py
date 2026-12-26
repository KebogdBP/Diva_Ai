"""Owner replies to a failed-download alert from the Diva AI bot account."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

import logging
import re

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message

from diva.interfaces.telegram.job_notifier import SUPPORT_ALERT_PREFIX

logger = logging.getLogger(__name__)
_TARGET_PATTERN = re.compile(r"^Чат ID: ([1-9][0-9]*)$", re.MULTILINE)


def support_reply_target(message: Message, *, support_chat_id: int, bot_id: int) -> int | None:
    """Only a private reply to an authentic bot alert may choose a recipient."""
    sender = message.from_user
    original = message.reply_to_message
    if (
        sender is None
        or sender.id != support_chat_id
        or message.chat.id != support_chat_id
        or message.chat.type != "private"
        or original is None
        or original.chat.id != support_chat_id
        or original.from_user is None
        or original.from_user.id != bot_id
        or not (original.text or "").startswith(f"{SUPPORT_ALERT_PREFIX}\n\n")
    ):
        return None
    match = _TARGET_PATTERN.search(original.text or "")
    return int(match.group(1)) if match is not None else None


async def handle_support_reply(message: Message, bot: Bot, *, support_chat_id: int) -> None:
    if message.from_user is None or message.from_user.id != support_chat_id:
        return
    if message.chat.id != support_chat_id or message.chat.type != "private":
        return
    target_id = support_reply_target(message, support_chat_id=support_chat_id, bot_id=bot.id)
    if target_id is None:
        await message.answer("↩️ Ответьте командой /reply на моё уведомление об ошибке.")
        return
    parts = (message.text or "").split(maxsplit=1)
    reply_text = parts[1].strip() if len(parts) == 2 else ""
    if not reply_text or len(reply_text) > 4000:
        await message.answer("✍️ Напишите после /reply текст длиной до 4000 символов.")
        return
    try:
        await bot.send_message(target_id, reply_text, parse_mode=None)
    except TelegramAPIError as error:
        logger.warning(
            "Support reply delivery failed: target=%s error=%s",
            target_id,
            type(error).__name__,
        )
        await message.answer(
            "😔 Не смогла доставить сообщение. Возможно, пользователь заблокировал бота."
        )
        return
    logger.info("Support reply delivered: target=%s operator=%s", target_id, support_chat_id)
    await message.answer("✅ Я отправила ваше сообщение пользователю от имени Diva AI.")


def build_support_reply_router(support_chat_id: int) -> Router:
    router = Router(name="support_reply")

    async def reply(message: Message, bot: Bot) -> None:
        await handle_support_reply(message, bot, support_chat_id=support_chat_id)

    router.message.register(reply, Command("reply"))
    return router
