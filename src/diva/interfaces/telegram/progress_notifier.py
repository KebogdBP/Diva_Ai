"""Live Telegram progress for durable media jobs."""

from __future__ import annotations

import time
from collections.abc import Callable

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from diva.application.durable_media import MediaProgressSession
from diva.core.identifiers import OperationId
from diva.core.jobs import Job
from diva.core.media import MediaProgress, ProgressUnit
from diva.interfaces.telegram.download_menus import completed_download_keyboard


class TelegramMediaProgressNotifier:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._sessions: dict[str, TelegramMediaProgressSession] = {}

    async def begin(self, job: Job) -> MediaProgressSession | None:
        try:
            chat_id = int(job.payload.get("chat_id") or "")
        except ValueError:
            return None
        if chat_id == 0:
            return None
        key = str(job.operation_id)
        existing = self._sessions.get(key)
        if existing is not None:
            existing.set_attempt(job.attempt, job.max_attempts)
            await existing.retrying()
            return existing
        try:
            message = await self._bot.send_message(
                chat_id,
                "📥 Я начала загрузку…\n⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜ 0%",
            )
        except TelegramAPIError:
            return None
        session = TelegramMediaProgressSession(
            self._bot,
            chat_id,
            message.message_id,
            job.attempt,
            job.max_attempts,
            return_operation_id=(
                job.operation_id
                if job.payload.get("kind") == "download" and job.payload.get("url")
                else None
            ),
            on_terminal=lambda: self._sessions.pop(key, None),
        )
        self._sessions[key] = session
        return session


class TelegramMediaProgressSession:
    def __init__(
        self,
        bot: Bot,
        chat_id: int,
        message_id: int,
        attempt: int,
        max_attempts: int,
        *,
        return_operation_id: OperationId | None = None,
        on_terminal: Callable[[], object],
        monotonic: Callable[[], float] = time.monotonic,
        minimum_interval_seconds: float = 2.0,
        minimum_fraction_delta: float = 0.05,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._message_id = message_id
        self._attempt = attempt
        self._max_attempts = max_attempts
        self._return_operation_id = return_operation_id
        self._on_terminal = on_terminal
        self._monotonic = monotonic
        self._minimum_interval_seconds = minimum_interval_seconds
        self._minimum_fraction_delta = minimum_fraction_delta
        self._last_time = monotonic()
        self._last_fraction = 0.0

    def set_attempt(self, attempt: int, max_attempts: int) -> None:
        self._attempt = attempt
        self._max_attempts = max_attempts
        self._last_fraction = 0.0

    async def retrying(self) -> None:
        await self._edit(
            f"🔄 Я повторяю загрузку — попытка {self._attempt}/{self._max_attempts}…\n"
            "⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜ 0%"
        )

    async def report(self, progress: MediaProgress) -> None:
        now = self._monotonic()
        complete = progress.fraction >= 1.0
        enough_time = now - self._last_time >= self._minimum_interval_seconds
        enough_progress = progress.fraction - self._last_fraction >= self._minimum_fraction_delta
        if not complete and not (enough_time and enough_progress):
            return
        self._last_time = now
        self._last_fraction = progress.fraction
        percent = min(100, round(progress.fraction * 100))
        filled = min(10, percent // 10)
        bar = "🟪" * filled + "⬜" * (10 - filled)
        details = ""
        if progress.unit is ProgressUnit.BYTES:
            details = f"\n{_megabytes(progress.completed)} / {_megabytes(progress.total)} МБ"
        stage = "⚙️ Обрабатываю и готовлю файл…" if complete else "📥 Загружаю материал…"
        await self._edit(f"{stage}\n{bar} {percent}%{details}")

    async def succeeded(self) -> None:
        await self._edit("✅ Готово! Я уже отправила файл выше 💜")
        try:
            if self._return_operation_id is not None:
                await self._bot.send_message(
                    self._chat_id,
                    "✨ Бросай новую ссылку.",
                    reply_markup=completed_download_keyboard(self._return_operation_id),
                )
        except TelegramAPIError:
            pass
        finally:
            self._on_terminal()

    async def failed(self) -> None:
        if self._attempt < self._max_attempts:
            await self._edit(
                "🌐 Загрузка прервалась. Если ошибка временная, "
                "я автоматически попробую ещё раз… 🔄"
            )
            return
        await self._edit("⚠️ Мне не удалось завершить загрузку после нескольких попыток 😔")
        self._on_terminal()

    async def cancelled(self) -> None:
        await self._edit("❌ Хорошо, я остановила загрузку.")
        self._on_terminal()

    async def _edit(self, text: str) -> None:
        try:
            await self._bot.edit_message_text(
                text,
                chat_id=self._chat_id,
                message_id=self._message_id,
            )
        except TelegramAPIError:
            return


def _megabytes(value: int) -> str:
    return f"{value / (1024 * 1024):.1f}"
