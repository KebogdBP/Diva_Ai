"""Best-effort visual signature for Diva's conversational moments."""

from __future__ import annotations

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message


async def send_persona_sticker(message: Message, sticker_id: str | None) -> None:
    """Send Diva's portrait when configured, without blocking the text response."""

    if sticker_id is None:
        return
    try:
        await message.answer_sticker(sticker_id)
    except TelegramAPIError:
        # The text response is more important than optional visual branding.
        return
