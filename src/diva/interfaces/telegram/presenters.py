"""Russian Telegram presentation without transport or business logic."""

# ruff: noqa: RUF001 - user-facing text is intentionally Russian.

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from diva.application.session_service import CancelOutcome, OperationSummary
from diva.core.errors import DivaError, ErrorCode
from diva.core.operations import OperationStatus

_STATUS_MESSAGES: Mapping[OperationStatus, str] = MappingProxyType(
    {
        OperationStatus.PENDING: "🌷 Запрос принят и скоро начнёт выполняться.",
        OperationStatus.QUEUED: "🌷 Запрос ждёт своей очереди. Я начну автоматически.",
        OperationStatus.RUNNING: "⚙️ Я уже работаю над вашим запросом.",
        OperationStatus.DELIVERING: "📨 Всё готово — отправляю результат.",
        OperationStatus.SUCCEEDED: "✅ Готово! Я завершила работу.",
        OperationStatus.FAILED: "😔 В этот раз завершить работу не получилось.",
        OperationStatus.CANCELLED: "❌ Этот запрос был отменён.",
    }
)

_TASK_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "video.download": "скачать видео",
        "video.convert": "подготовить видео",
        "video.trim": "обрезать видео",
        "video.gif": "создать GIF",
        "audio.download": "подготовить аудио",
        "audio.extract_from_video": "извлечь аудио из видео",
        "audio.convert": "конвертировать аудио",
        "audio.compress": "сжать аудио",
        "audio.trim": "обрезать аудио",
        "transcript.create": "подготовить транскрипт",
        "advanced.generate": "создать изображение",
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
        ErrorCode.MEDIA_VERIFICATION_REQUIRED: (
            "🔒 Площадка попросила подтвердить, что запрос делает человек. "
            "Пришли мне исходный файл, и я помогу его обработать 💜"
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
    def start(self, *, chat_enabled: bool = False) -> str:
        chat_hint = (
            "💬 Или нажмите «Поговорить с Diva» и задайте мне любой вопрос.\n"
            if chat_enabled
            else ""
        )
        return (
            "👋 Привет! Меня зовут Diva — я ваша умная помощница в Diva_Ai 💜\n\n"
            "Я готова помочь с видео, аудио, изображениями, документами и AI. Всё просто:\n"
            "1️⃣ Пришлите мне ссылку или файл.\n"
            "2️⃣ Выберите нужное действие кнопкой.\n"
            "3️⃣ Я всё обработаю и пришлю результат сюда.\n\n"
            f"{chat_hint}"
            "✨ Давайте начнём — отправьте ссылку или файл."
        )

    def help(self, capabilities: Sequence[str], *, chat_enabled: bool = False) -> str:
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
        chat_hint = (
            "\n💬 Для обычного разговора нажмите «Поговорить с Diva» или отправьте /diva."
            if chat_enabled
            else ""
        )
        return (
            "💜 Я Diva. Вот как со мной работать:\n\n"
            "🔗 Пришлите ссылку — я предложу скачать видео или аудио.\n"
            "📎 Пришлите файл — я покажу подходящие действия.\n"
            "👆 Нажмите кнопку, а обо всём остальном позабочусь я.\n\n"
            f"✨ Сейчас я умею:\n{available}\n"
            f"{generation_hint}{chat_hint}\n\n"
            "Если задача выполняется долго, нажмите «📊 Статус» — я всё проверю."
        )

    def link_prompt(self) -> str:
        return "🔗 Ссылка получена — я готова помочь. Что вы хотите получить?"

    def unknown_input(self) -> str:
        return (
            "💜 Я не поняла, что нужно сделать. Пришлите ссылку или файл, либо позовите "
            "меня командой /diva, чтобы начать разговор."
        )

    def status(self, summary: OperationSummary | None) -> str:
        if summary is None:
            return "🌸 Сейчас у меня нет активных задач. Пришлите ссылку или файл — и начнём."
        task = _TASK_LABELS.get(summary.capability_id, "обработать ваш материал")
        return (
            "📊 Вот что происходит с последним запросом:\n"
            f"🎯 Задача: {task}.\n"
            f"{_STATUS_MESSAGES[summary.status]}\n\n"
            "Ничего дополнительно делать не нужно — результат появится прямо здесь 💜"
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

    def unexpected_error(self, _correlation_id: str) -> str:
        return (
            "😔 Что-то пошло не так. Я уже сохранила детали ошибки для диагностики. "
            "Попробуйте ещё раз чуть позже, пожалуйста 💜"
        )


def accepted_message(*, duplicate: bool = False) -> str:
    if duplicate:
        return (
            "🌷 Я уже занимаюсь этим запросом.\n"
            "Повторно запускать ничего не нужно — результат появится здесь 💜"
        )
    return (
        "✨ Всё принято! Я уже начала работу.\nКак только закончу, сразу пришлю результат сюда 💜"
    )
