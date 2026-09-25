"""Russian Telegram presentation without transport or business logic."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from diva.application.session_service import CancelOutcome, OperationSummary
from diva.core.errors import DivaError, ErrorCode
from diva.core.operations import OperationStatus

_STATUS_LABELS: Mapping[OperationStatus, str] = MappingProxyType(
    {
        OperationStatus.PENDING: "ожидает запуска",
        OperationStatus.QUEUED: "в очереди",
        OperationStatus.RUNNING: "выполняется",
        OperationStatus.DELIVERING: "отправляется",
        OperationStatus.SUCCEEDED: "завершена",
        OperationStatus.FAILED: "завершилась с ошибкой",
        OperationStatus.CANCELLED: "отменена",
    }
)

_ERROR_MESSAGES: Mapping[ErrorCode, str] = MappingProxyType(
    {
        ErrorCode.INTERNAL: "😔 Ой, у меня не получилось выполнить запрос.",
        ErrorCode.VALIDATION: "🌷 Проверьте данные, пожалуйста, и попробуйте ещё раз.",
        ErrorCode.NOT_FOUND: "🔎 Я не смогла найти запрошенный материал.",
        ErrorCode.CONFLICT: "🔄 Похоже, этот запрос уже обработан или успел измениться.",
        ErrorCode.FORBIDDEN: "🔐 У меня нет разрешения открыть для вас эту операцию.",
        ErrorCode.INVALID_OPERATION_TRANSITION: "🔄 Эта операция уже перешла на другой этап.",
        ErrorCode.CAPABILITY_NOT_FOUND: "🧩 Эта возможность у меня пока недоступна.",
        ErrorCode.DUPLICATE_CAPABILITY: "✨ Эта возможность у меня уже подключена.",
        ErrorCode.TEMPORARY_UNAVAILABLE: (
            "⏳ Сервис сейчас занят. Попробуйте чуть позже, пожалуйста."
        ),
        ErrorCode.UNSUPPORTED_INPUT: "🙈 Такой формат или ссылку я пока не умею обрабатывать.",
        ErrorCode.LIMIT_EXCEEDED: "📦 Материал превышает допустимый лимит.",
        ErrorCode.CAPABILITY_DISABLED: "🛠 Эта возможность у меня временно отключена.",
        ErrorCode.OPERATION_CANCELLED: "✅ Я отменила операцию.",
        ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE: "☁️ Внешний сервис пока не отвечает.",
        ErrorCode.OPERATION_TIMEOUT: "⏱ Я остановила операцию: она выполнялась слишком долго.",
        ErrorCode.DELIVERY: "📨 Я не смогла отправить результат. Попробуйте чуть позже.",
    }
)


class RussianPresenter:
    def start(self) -> str:
        return (
            "👋 Привет! Меня зовут Diva — я ваша умная помощница в Diva_Ai 💜\n\n"
            "Я готова помочь с видео, аудио, изображениями, документами и AI. Всё просто:\n"
            "1️⃣ Пришлите мне ссылку или файл.\n"
            "2️⃣ Выберите нужное действие кнопкой.\n"
            "3️⃣ Я всё обработаю и пришлю результат сюда.\n\n"
            "✨ Давайте начнём — отправьте ссылку или файл."
        )

    def help(self, capabilities: Sequence[str]) -> str:
        groups = []
        if any(item.startswith("video.") for item in capabilities):
            groups.append("🎬 Видео: скачать, конвертировать, обрезать, сделать GIF")
        if any(item.startswith("audio.") for item in capabilities):
            groups.append("🎧 Аудио: скачать MP3, извлечь, сжать, обрезать")
        if any(item.startswith("image.") for item in capabilities):
            groups.append("🖼 Изображения: изменить размер, сжать, повернуть, конвертировать")
        if any(item.startswith("document.") for item in capabilities):
            groups.append("📄 Документы: PDF, страницы, объединение и конвертация")
        if any(item.startswith("transcript.") for item in capabilities):
            groups.append("📝 Расшифровка видео и аудио")
        image_generation_enabled = "advanced.generate" in capabilities
        if image_generation_enabled:
            groups.append("✨ AI-изображения: создание по вашему описанию")
        available = "\n".join(groups) or "Обработка медиа временно недоступна."
        generation_hint = (
            "\n🎨 Для новой AI-картинки отправьте /aigenerate — затем я попрошу описание."
            if image_generation_enabled
            else ""
        )
        return (
            "💜 Я Diva. Вот как со мной работать:\n\n"
            "🔗 Пришлите ссылку — я предложу скачать видео или аудио.\n"
            "📎 Пришлите файл — я покажу подходящие действия.\n"
            "👆 Нажмите кнопку, а обо всём остальном позабочусь я.\n\n"
            f"✨ Сейчас я умею:\n{available}\n"
            f"{generation_hint}\n\n"
            "Если задача выполняется долго, нажмите «📊 Статус» — я всё проверю."
        )

    def link_prompt(self) -> str:
        return "🔗 Ссылка получена — я готова помочь. Что вы хотите получить?"

    def unknown_input(self) -> str:
        return (
            "💜 Я пока не общаюсь как обычный чат-бот, но с радостью обработаю ваш материал. "
            "Пришлите ссылку или файл — я сразу предложу понятные кнопки."
        )

    def status(self, summary: OperationSummary | None) -> str:
        if summary is None:
            return "🌸 У вас пока нет операций. Пришлите ссылку или файл — и я начну."
        return (
            f"📊 Я проверила последнюю операцию:\n"
            f"• Задача: {summary.capability_id}\n"
            f"• Статус: {_STATUS_LABELS[summary.status]}\n"
            f"• Стоимость: {summary.cost_microunits} μ-credit\n"
            f"• ID: {summary.operation_id}"
        )

    def cancel(self, outcome: CancelOutcome) -> str:
        messages = {
            CancelOutcome.CANCELLED: "✅ Я отменила операцию.",
            CancelOutcome.NOTHING_TO_CANCEL: "🌿 Сейчас нет активной операции для отмены.",
            CancelOutcome.ALREADY_FINISHED: (
                "✨ Эта операция уже завершена — отменять её больше не нужно."
            ),
        }
        return messages[outcome]

    def error(self, error: DivaError) -> str:
        return _ERROR_MESSAGES[error.code]

    def unexpected_error(self, correlation_id: str) -> str:
        return (
            "😔 У меня произошла внутренняя ошибка. Я сохранила код для диагностики: "
            f"{correlation_id}"
        )
