"""Thin, independently flagged Telegram menus for media modules."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from diva.application.session_service import TelegramShell
from diva.interfaces.telegram.middleware import ErrorBoundaryMiddleware
from diva.interfaces.telegram.presenters import RussianPresenter

_LABELS = {
    "video.inspect": "анализ",
    "video.download": "загрузка по ссылке",
    "video.convert": "конвертация",
    "video.trim": "обрезка",
    "video.gif": "GIF",
    "audio.inspect": "анализ",
    "audio.download": "загрузка по ссылке",
    "audio.extract_from_video": "извлечение из видео",
    "audio.convert": "конвертация",
    "audio.compress": "сжатие",
    "audio.trim": "обрезка",
}


def build_media_router(
    module: str,
    shell: TelegramShell,
    presenter: RussianPresenter,
) -> Router:
    if module not in {"video", "audio"}:
        raise ValueError("media router module must be video or audio")
    router = Router(name=module)

    async def menu(message: Message) -> None:
        enabled = await shell.enabled_capabilities()
        labels = [_LABELS[item] for item in enabled if item.startswith(f"{module}.")]
        title = "Видео" if module == "video" else "Аудио"
        await message.answer(f"{title}: " + ", ".join(labels))

    router.message.register(menu, Command(module))
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    return router
