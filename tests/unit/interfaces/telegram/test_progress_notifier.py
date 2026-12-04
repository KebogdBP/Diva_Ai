from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

from diva.core.capabilities import ResourceClass
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job
from diva.core.media import MediaProgress, ProgressUnit
from diva.interfaces.telegram.progress_notifier import (
    TelegramMediaProgressNotifier,
    TelegramMediaProgressSession,
)


class Bot:
    def __init__(self) -> None:
        self.sent = []
        self.edited = []

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=77)

    async def edit_message_text(self, text: str, **kwargs):
        self.edited.append((text, kwargs))


def job(*, attempt: int = 1) -> Job:
    from datetime import UTC, datetime

    now = datetime(2026, 9, 25, tzinfo=UTC)
    item = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        resource_class=ResourceClass.NETWORK,
        queue="network",
        max_attempts=3,
        payload={"chat_id": "100", "handler": "media"},
        now=now,
    )
    for _ in range(attempt):
        item = item.start(at=now)
        if item.attempt < attempt:
            item = item.fail(error_code="temporary_unavailable", at=now).retry(
                at=now,
                available_at=now,
            )
    return item


def download_job() -> Job:
    item = job()
    return replace(
        item,
        payload={
            "chat_id": "100",
            "handler": "media",
            "kind": "download",
            "url": "https://example.com/video",
        },
    )


def test_notifier_sends_one_message_and_reuses_it_for_retry() -> None:
    bot = Bot()
    notifier = TelegramMediaProgressNotifier(cast(Any, bot))

    first = asyncio.run(notifier.begin(job()))
    second = asyncio.run(notifier.begin(job(attempt=2)))

    assert first is second
    assert len(bot.sent) == 1
    assert "попытка 2/3" in bot.edited[-1][0]


def test_progress_session_renders_bar_bytes_and_terminal_states() -> None:
    bot = Bot()
    now = [0.0]
    terminal = []
    session = TelegramMediaProgressSession(
        cast(Any, bot),
        100,
        77,
        1,
        3,
        on_terminal=lambda: terminal.append(True),
        monotonic=lambda: now[0],
        minimum_interval_seconds=1,
    )

    now[0] = 2
    asyncio.run(
        session.report(MediaProgress(5 * 1024 * 1024, 10 * 1024 * 1024, ProgressUnit.BYTES))
    )
    asyncio.run(session.failed())
    asyncio.run(session.succeeded())

    assert "🟪🟪🟪🟪🟪⬜⬜⬜⬜⬜ 50%" in bot.edited[0][0]
    assert "5.0 / 10.0 МБ" in bot.edited[0][0]
    assert "автоматически попробую" in bot.edited[1][0]
    assert "Готово" in bot.edited[2][0]
    assert terminal == [True]


def test_progress_session_marks_final_failure_and_cancellation() -> None:
    bot = Bot()
    terminal = []
    session = TelegramMediaProgressSession(
        cast(Any, bot),
        100,
        77,
        3,
        3,
        on_terminal=lambda: terminal.append(True),
    )
    asyncio.run(session.failed())

    cancelled = TelegramMediaProgressSession(
        cast(Any, bot),
        100,
        78,
        1,
        3,
        on_terminal=lambda: terminal.append(True),
    )
    asyncio.run(cancelled.cancelled())

    assert "передаю детали в техподдержку" in bot.edited[0][0]
    assert "остановила" in bot.edited[1][0]
    assert terminal == [True, True]


def test_download_success_offers_return_to_the_same_link() -> None:
    bot = Bot()
    notifier = TelegramMediaProgressNotifier(cast(Any, bot))

    session = asyncio.run(notifier.begin(download_job()))
    assert session is not None
    asyncio.run(session.succeeded())

    assert bot.sent[-1][1] == "✨ Бросай новую ссылку."
    keyboard = bot.sent[-1][2]["reply_markup"]
    button = keyboard.inline_keyboard[0][0]
    assert button.text == "↩️ Вернуться к этой ссылке"
    assert button.callback_data == "l:r:20000000-0000-4000-8000-000000000001"
