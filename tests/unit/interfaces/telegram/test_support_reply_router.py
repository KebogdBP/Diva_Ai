# ruff: noqa: RUF001 - test messages are intentionally Russian.

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from diva.interfaces.telegram.support_reply_router import handle_support_reply, support_reply_target


def message(
    *,
    sender: int = 777,
    chat_id: int = 777,
    chat_type: str = "private",
    original=None,
    text: str = "/reply Готово 💜",
):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=sender),
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        reply_to_message=original,
        text=text,
        answer=AsyncMock(),
    )


def alert(
    *,
    sender: int = 999,
    text: str = "🚨 Не удалось скачать материал\n\nЧат ID: 12345\nПричина: ошибка",
):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=sender),
        chat=SimpleNamespace(id=777, type="private"),
        text=text,
    )


def test_support_reply_delivers_from_bot_to_alert_recipient() -> None:
    bot = SimpleNamespace(id=999, send_message=AsyncMock())
    incoming = message(original=alert())

    asyncio.run(handle_support_reply(incoming, bot, support_chat_id=777))

    bot.send_message.assert_awaited_once_with(12345, "Готово 💜", parse_mode=None)
    incoming.answer.assert_awaited_once()


def test_support_reply_refuses_forged_or_unrelated_messages() -> None:
    bot = SimpleNamespace(id=999, send_message=AsyncMock())
    for incoming in (
        message(sender=888, original=alert()),
        message(chat_type="group", original=alert()),
        message(original=alert(sender=888)),
        message(original=alert(text="Чат ID: 12345")),
        message(original=alert(text="🚨 Не удалось скачать материал\n\nЧат ID: неизвестно")),
    ):
        asyncio.run(handle_support_reply(incoming, bot, support_chat_id=777))
        assert support_reply_target(incoming, support_chat_id=777, bot_id=999) is None
    bot.send_message.assert_not_awaited()


def test_support_reply_requires_text_and_bounded_length() -> None:
    bot = SimpleNamespace(id=999, send_message=AsyncMock())
    for text in ("/reply", "/reply " + "a" * 4001):
        incoming = message(original=alert(), text=text)
        asyncio.run(handle_support_reply(incoming, bot, support_chat_id=777))
        incoming.answer.assert_awaited_once()
    bot.send_message.assert_not_awaited()
