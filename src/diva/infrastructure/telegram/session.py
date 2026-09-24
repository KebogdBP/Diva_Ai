"""Build aiogram sessions for the public or local Telegram Bot API."""

from __future__ import annotations

from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer


def build_telegram_session(
    *,
    api_base_url: str | None,
    timeout_seconds: int,
) -> AiohttpSession:
    if api_base_url is None:
        return AiohttpSession(timeout=timeout_seconds)
    return AiohttpSession(
        api=TelegramAPIServer.from_base(api_base_url, is_local=True),
        timeout=timeout_seconds,
    )
