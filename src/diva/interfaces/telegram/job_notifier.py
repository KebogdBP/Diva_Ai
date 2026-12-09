"""Best-effort user and support notification for terminal background failures."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from diva.core.errors import (
    LimitExceededError,
    MediaRegionRestrictedError,
    MediaUnavailableError,
    MediaVerificationRequiredError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.jobs import Job


class TelegramJobFailureNotifier:
    def __init__(self, bot: Bot, *, support_chat_id: int | None = None) -> None:
        self._bot = bot
        self._support_chat_id = support_chat_id

    async def __call__(self, job: Job, error: BaseException) -> None:
        chat_id = _parse_chat_id(job.payload.get("chat_id"))
        if chat_id is not None:
            await self._send(chat_id, _user_message(job, error))

        if self._support_chat_id is None or job.payload.get("kind") != "download":
            return
        url = job.payload.get("url", "").strip()
        if not url:
            return
        module = job.payload.get("module", "неизвестно")
        owner_user_id = job.payload.get("owner_user_id", "неизвестно")
        diagnostic = _diagnostic(error)
        await self._send(
            self._support_chat_id,
            "🚨 Не удалось скачать материал\n\n"
            f"Ссылка: {_truncate(_one_line(url), 1800)}\n"
            f"Тип: {_truncate(_one_line(module), 80)}\n"
            f"Пользователь ID: {_truncate(_one_line(owner_user_id), 80)}\n"
            f"Чат ID: {chat_id if chat_id is not None else 'неизвестно'}\n"
            f"Попыток: {job.attempt}/{job.max_attempts}\n"
            f"Операция: {job.operation_id}\n"
            f"Причина: {diagnostic}",
            disable_web_page_preview=True,
        )

    async def _send(
        self,
        chat_id: int,
        text: str,
        *,
        disable_web_page_preview: bool = False,
    ) -> None:
        try:
            await self._bot.send_message(
                chat_id,
                text,
                disable_web_page_preview=disable_web_page_preview,
            )
        except TelegramAPIError:
            return


def _diagnostic(error: BaseException) -> str:
    if isinstance(error, MediaVerificationRequiredError):
        category = "YouTube запросил временную антибот-проверку"
    elif isinstance(error, MediaRegionRestrictedError):
        category = "материал недоступен в текущем VPN-регионе"
    elif isinstance(error, MediaUnavailableError):
        category = "материал недоступен, удалён, закрыт или заблокирован"
    elif isinstance(error, LimitExceededError):
        category = "превышен допустимый размер файла"
    elif isinstance(error, (UnsupportedInputError, ValidationError)):
        category = "ссылка или формат не поддерживается"
    else:
        category = "ошибка загрузки после повторных попыток"
    return f"{category} ({type(error).__name__})"


def _user_message(job: Job, error: BaseException) -> str:
    subject = "ссылку" if job.payload.get("url", "").strip() else "информацию об ошибке"
    if isinstance(error, MediaVerificationRequiredError):
        return (
            "🥺 YouTube временно проверяет запросы от сервера.\n"
            "Я повторила загрузку через VPN, но пока не получилось 💜\n"
            "Попробуй скачать файл немного позже — я уже передала ссылку техподдержке 🌷"
        )
    if isinstance(error, MediaRegionRestrictedError):
        return (
            "🥺 Этот материал недоступен в текущем VPN-регионе.\n"
            "Для него нужен другой регион подключения. "
            "Я уже передала ссылку техподдержке 💜"
        )
    return (
        "🥺 Прости, пожалуйста, в этот раз у меня не получилось подготовить файл.\n"
        f"Я уже передала {subject} техподдержке — мы всё проверим 💜\n"
        "Попробуй скачать его немного позже. Мы уже работаем над исправлением 🌷"
    )


def _parse_chat_id(raw: str | None) -> int | None:
    try:
        chat_id = int(raw or "")
    except ValueError:
        return None
    return chat_id or None


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return f"{value[: limit - 1]}…"
