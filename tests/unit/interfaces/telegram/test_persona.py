from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest

from diva.interfaces.telegram.persona import send_persona_sticker


def test_persona_sticker_is_optional() -> None:
    message = SimpleNamespace(answer_sticker=AsyncMock())

    asyncio.run(send_persona_sticker(message, None))  # type: ignore[arg-type]

    message.answer_sticker.assert_not_awaited()


def test_persona_sticker_failure_does_not_block_text_flow() -> None:
    message = SimpleNamespace(
        answer_sticker=AsyncMock(
            side_effect=TelegramBadRequest(method=object(), message="sticker unavailable")
        )
    )

    asyncio.run(send_persona_sticker(message, "persona-file-id"))  # type: ignore[arg-type]

    message.answer_sticker.assert_awaited_once_with("persona-file-id")
