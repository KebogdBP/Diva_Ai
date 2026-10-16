from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID

from diva.core.capabilities import ResourceClass
from diva.core.errors import LimitExceededError, MediaUnavailableError, ValidationError
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job
from diva.interfaces.telegram.job_notifier import TelegramJobFailureNotifier


def job(*, chat_id: str = "100") -> Job:
    return Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        resource_class=ResourceClass.NETWORK,
        queue="network",
        max_attempts=1,
        payload={"handler": "media", "chat_id": chat_id},
        now=datetime(2026, 9, 25, tzinfo=UTC),
    )


def test_notifier_sends_safe_actionable_failure_messages() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot)  # type: ignore[arg-type]

    asyncio.run(notifier(job(), LimitExceededError("private")))
    asyncio.run(notifier(job(), MediaUnavailableError("private")))
    asyncio.run(notifier(job(), ValidationError("private")))
    asyncio.run(notifier(job(), RuntimeError("private")))

    messages = [call.args[1] for call in bot.send_message.await_args_list]
    assert "больше допустимого" in messages[0]
    assert "заблокирован правообладателем" in messages[1]
    assert "не умею обрабатывать" in messages[2]
    assert "нескольких попыток" in messages[3]
    assert all("private" not in message for message in messages)


def test_notifier_ignores_jobs_without_delivery_chat() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot)  # type: ignore[arg-type]

    asyncio.run(notifier(job(chat_id="invalid"), RuntimeError()))

    bot.send_message.assert_not_awaited()
