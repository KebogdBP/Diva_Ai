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
        ErrorCode.INTERNAL: "Не удалось выполнить запрос.",
        ErrorCode.VALIDATION: "Проверьте данные запроса и попробуйте снова.",
        ErrorCode.NOT_FOUND: "Запрошенный объект не найден.",
        ErrorCode.CONFLICT: "Запрос уже обработан или состояние успело измениться.",
        ErrorCode.FORBIDDEN: "У вас нет доступа к этой операции.",
        ErrorCode.INVALID_OPERATION_TRANSITION: "Операция уже находится в другом состоянии.",
        ErrorCode.CAPABILITY_NOT_FOUND: "Эта возможность пока недоступна.",
        ErrorCode.DUPLICATE_CAPABILITY: "Возможность уже зарегистрирована.",
        ErrorCode.TEMPORARY_UNAVAILABLE: "Сервис временно недоступен. Попробуйте позже.",
        ErrorCode.UNSUPPORTED_INPUT: "Этот формат или тип файла пока не поддерживается.",
        ErrorCode.LIMIT_EXCEEDED: "Запрос превышает допустимый лимит.",
        ErrorCode.CAPABILITY_DISABLED: "Эта возможность временно отключена.",
        ErrorCode.OPERATION_CANCELLED: "Операция отменена.",
        ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE: "Внешний сервис временно недоступен.",
        ErrorCode.OPERATION_TIMEOUT: "Операция заняла слишком много времени и остановлена.",
        ErrorCode.DELIVERY: "Не удалось отправить результат. Попробуйте позже.",
    }
)


class RussianPresenter:
    def start(self) -> str:
        return (
            "👋 Здравствуйте! Я Diva_Ai.\n\n"
            "Здесь всё просто:\n"
            "1. Отправьте мне ссылку или файл.\n"
            "2. Выберите нужное действие кнопкой.\n"
            "3. Дождитесь готового результата.\n\n"
            "Можно начать прямо сейчас — просто пришлите ссылку на видео."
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
        available = "\n".join(groups) or "Обработка медиа временно недоступна."
        return (
            "ℹ️ Как пользоваться Diva_Ai\n\n"
            "• Пришлите ссылку — я предложу скачать видео или аудио.\n"
            "• Пришлите файл — я покажу подходящие действия.\n"
            "• Нажмите кнопку и дождитесь результата.\n\n"
            f"Сейчас доступно:\n{available}\n\n"
            "Если задача выполняется долго, нажмите «📊 Статус»."
        )

    def link_prompt(self) -> str:
        return "🔗 Ссылка получена. Что вы хотите получить?"

    def unknown_input(self) -> str:
        return (
            "Я пока не общаюсь как чат-бот. Пришлите ссылку на медиа или загрузите файл, "
            "а затем выберите действие кнопкой."
        )

    def status(self, summary: OperationSummary | None) -> str:
        if summary is None:
            return "У вас пока нет операций."
        return (
            f"Последняя операция: {summary.capability_id}\n"
            f"Статус: {_STATUS_LABELS[summary.status]}\n"
            f"Фактическая стоимость: {summary.cost_microunits} μ-credit\n"
            f"ID: {summary.operation_id}"
        )

    def cancel(self, outcome: CancelOutcome) -> str:
        messages = {
            CancelOutcome.CANCELLED: "Операция отменена.",
            CancelOutcome.NOTHING_TO_CANCEL: "Нет активной операции для отмены.",
            CancelOutcome.ALREADY_FINISHED: (
                "Операция уже завершена; повторная отмена не требуется."
            ),
        }
        return messages[outcome]

    def error(self, error: DivaError) -> str:
        return _ERROR_MESSAGES[error.code]

    def unexpected_error(self, correlation_id: str) -> str:
        return f"Произошла внутренняя ошибка. Код обращения: {correlation_id}"
