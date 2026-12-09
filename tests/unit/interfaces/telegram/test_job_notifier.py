from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID

from diva.core.capabilities import ResourceClass
from diva.core.errors import (
    LimitExceededError,
    MediaRegionRestrictedError,
    MediaUnavailableError,
    MediaVerificationRequiredError,
    ValidationError,
)
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job
from diva.interfaces.telegram.job_notifier import TelegramJobFailureNotifier


def job(*, chat_id: str = "100", download: bool = False) -> Job:
    payload = {"handler": "media", "chat_id": chat_id}
    if download:
        payload.update(
            {
                "kind": "download",
                "module": "audio",
                "url": "https://example.com/watch?v=123",
                "owner_user_id": "42",
            }
        )
    return Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        resource_class=ResourceClass.NETWORK,
        queue="network",
        max_attempts=1,
        payload=payload,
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
    assert all("Прости, пожалуйста" in message for message in messages)
    assert all(
        "передала информацию об ошибке техподдержке"  # noqa: RUF001
        in message
        for message in messages
    )
    assert all("немного позже" in message for message in messages)
    assert all("private" not in message for message in messages)


def test_notifier_sends_download_url_and_diagnostics_to_support() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot, support_chat_id=777)  # type: ignore[arg-type]

    asyncio.run(notifier(job(download=True), MediaUnavailableError("private diagnostic")))

    assert bot.send_message.await_count == 2
    support_call = bot.send_message.await_args_list[1]
    assert support_call.args[0] == 777
    assert "https://example.com/watch?v=123" in support_call.args[1]
    assert "Пользователь ID: 42" in support_call.args[1]
    assert "MediaUnavailableError" in support_call.args[1]
    assert "private diagnostic" not in support_call.args[1]
    assert support_call.kwargs["disable_web_page_preview"] is True
    assert "передала ссылку техподдержке" in bot.send_message.await_args_list[0].args[1]


def test_notifier_distinguishes_youtube_verification_from_region() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot, support_chat_id=777)  # type: ignore[arg-type]

    asyncio.run(
        notifier(job(download=True), MediaVerificationRequiredError("private verification"))
    )
    verification_user = bot.send_message.await_args_list[0].args[1]
    verification_support = bot.send_message.await_args_list[1].args[1]
    assert "временно проверяет запросы" in verification_user
    assert "повторила загрузку через VPN" in verification_user
    assert "антибот-проверку" in verification_support
    assert "private verification" not in verification_support

    bot.send_message.reset_mock()
    asyncio.run(notifier(job(download=True), MediaRegionRestrictedError("private region")))
    region_user = bot.send_message.await_args_list[0].args[1]
    region_support = bot.send_message.await_args_list[1].args[1]
    assert "недоступен в текущем VPN-регионе" in region_user
    assert "другой регион" in region_user
    assert "VPN-регионе" in region_support
    assert "private region" not in region_support


def test_notifier_does_not_alert_support_for_non_download_jobs() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot, support_chat_id=777)  # type: ignore[arg-type]

    asyncio.run(notifier(job(), RuntimeError("private")))

    bot.send_message.assert_awaited_once()


def test_notifier_ignores_jobs_without_delivery_chat() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot)  # type: ignore[arg-type]

    asyncio.run(notifier(job(chat_id="invalid"), RuntimeError()))

    bot.send_message.assert_not_awaited()


def test_notifier_alerts_support_even_when_delivery_chat_is_invalid() -> None:
    bot = type("Bot", (), {"send_message": AsyncMock()})()
    notifier = TelegramJobFailureNotifier(bot, support_chat_id=777)  # type: ignore[arg-type]

    asyncio.run(notifier(job(chat_id="invalid", download=True), RuntimeError("private")))

    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.args[0] == 777
    assert "Чат ID: неизвестно" in bot.send_message.await_args.args[1]
    assert "private" not in bot.send_message.await_args.args[1]
