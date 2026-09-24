from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from diva.interfaces.telegram.media_router import build_media_router
from diva.interfaces.telegram.presenters import RussianPresenter


class Shell:
    async def enabled_capabilities(self):
        return ("video.trim", "audio.convert", "video.gif")


@pytest.mark.parametrize(
    ("module", "title", "expected"),
    [("video", "Видео", "обрезка"), ("audio", "Аудио", "конвертация")],
)
def test_media_router_exposes_only_its_enabled_menu(module: str, title: str, expected: str) -> None:
    router = build_media_router(module, Shell(), RussianPresenter())
    handler = router.message.handlers[0].callback
    message = SimpleNamespace(answer=AsyncMock())
    asyncio.run(handler(message))
    rendered = message.answer.await_args.args[0]
    assert title in rendered
    assert expected in rendered
    assert router.name == module


def test_media_router_rejects_unknown_module() -> None:
    with pytest.raises(ValueError):
        build_media_router("documents", Shell(), RussianPresenter())
