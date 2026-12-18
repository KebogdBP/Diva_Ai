# ruff: noqa: RUF001
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, ChatId, OperationId, TranscriptId, UserId
from diva.intelligence.durable import TranscriptionActionResult
from diva.intelligence.durable_text_export import TextExportActionResult, TextExportSubject
from diva.intelligence.exports import TranscriptExportFormat
from diva.intelligence.text_exports import TextExportFormat
from diva.interfaces.telegram import transcription_router
from diva.interfaces.telegram.callback_codec import (
    TextExportCallback,
    TextExportCallbackAction,
    TranscriptionCallback,
    decode_text_export_callback,
    encode_text_export_callback,
    encode_transcription_callback,
)
from diva.interfaces.telegram.presenters import RussianPresenter
from diva.interfaces.telegram.transcription_router import (
    TelegramTranscriptReadyNotifier,
    TelegramUrlContentReadyNotifier,
    build_transcription_router,
    handle_text_export_callback,
    handle_transcription_callback,
    knowledge_actions_keyboard,
    text_export_keyboard,
)


class Gateway:
    def __init__(self, *, duplicate: bool = False) -> None:
        self.duplicate = duplicate
        self.calls = []

    async def execute(self, artifact_id, output, **kwargs):
        self.calls.append((artifact_id, output, kwargs))
        return TranscriptionActionResult(
            OperationId(UUID("30000000-0000-4000-8000-000000000001")),
            self.duplicate,
            True,
        )


class ExportGateway:
    def __init__(self) -> None:
        self.calls = []

    async def execute(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return TextExportActionResult(
            OperationId(UUID("30000000-0000-4000-8000-000000000002")),
            False,
            True,
        )


def test_transcription_callback_enqueues_selected_export(monkeypatch) -> None:
    monkeypatch.setattr(transcription_router, "Message", SimpleNamespace)
    gateway = Gateway()
    artifact_id = ArtifactId(UUID("20000000-0000-4000-8000-000000000001"))
    message = SimpleNamespace(answer=AsyncMock())
    callback = SimpleNamespace(
        id="callback-1",
        data=encode_transcription_callback(
            TranscriptionCallback(TranscriptExportFormat.PDF, artifact_id)
        ),
        answer=AsyncMock(),
        message=message,
    )
    asyncio.run(
        handle_transcription_callback(
            callback,
            gateway,
            UserId(42),
            ChatId(100),  # type: ignore[arg-type]
        )
    )
    callback.answer.assert_awaited_once()
    assert gateway.calls[0][0:2] == (artifact_id, TranscriptExportFormat.PDF)
    assert gateway.calls[0][2]["idempotency_key"].endswith(":transcript:pdf")
    message.answer.assert_awaited_once()


def test_transcription_callback_requires_data_and_router_is_guarded() -> None:
    with pytest.raises(ValidationError):
        asyncio.run(
            handle_transcription_callback(  # type: ignore[arg-type]
                SimpleNamespace(data=None), Gateway(), UserId(1), ChatId(1)
            )
        )
    router = build_transcription_router(Gateway(), RussianPresenter())
    assert router.name == "transcription"
    assert len(router.callback_query.handlers) == 1


def test_transcript_ready_notifier_sends_knowledge_buttons() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    keyboard = knowledge_actions_keyboard(transcript_id)
    bot = SimpleNamespace(send_message=AsyncMock())

    asyncio.run(TelegramTranscriptReadyNotifier(bot).notify(100, transcript_id))

    assert len(keyboard.inline_keyboard) == 3
    assert [row[0].text for row in keyboard.inline_keyboard] == [
        "🧠 Проанализировать с AI",
        "❓ Задать вопрос",
        "🔄 Конвертировать",
    ]
    assert keyboard.inline_keyboard[-1][0].callback_data.startswith("e:1:m:t:")
    bot.send_message.assert_awaited_once()
    assert (
        bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard
        == keyboard.inline_keyboard
    )


def test_url_content_notifier_offers_transcript_and_comment_ai_actions() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    artifact_id = ArtifactId(UUID("20000000-0000-4000-8000-000000000001"))
    bot = SimpleNamespace(send_message=AsyncMock())
    notifier = TelegramUrlContentReadyNotifier(
        bot,
        knowledge_enabled=True,
        comments_analysis_enabled=True,
    )

    asyncio.run(notifier.transcript_ready(100, transcript_id))
    asyncio.run(notifier.comments_ready(100, artifact_id, translated=True))

    assert bot.send_message.await_count == 2
    transcript_keyboard = bot.send_message.await_args_list[0].kwargs["reply_markup"]
    comments_keyboard = bot.send_message.await_args_list[1].kwargs["reply_markup"]
    assert len(transcript_keyboard.inline_keyboard) == 3
    assert [row[0].text for row in comments_keyboard.inline_keyboard] == [
        "🧠 Проанализировать с AI",
        "❓ Задать вопрос",
        "🔄 Конвертировать",
    ]
    assert comments_keyboard.inline_keyboard[0][0].callback_data.startswith("a:1:comments_analyze:")
    assert "переведены на русский" in bot.send_message.await_args_list[1].args[1]


def test_url_content_notifier_hides_disabled_ai_actions() -> None:
    bot = SimpleNamespace(send_message=AsyncMock())
    notifier = TelegramUrlContentReadyNotifier(
        bot,
        knowledge_enabled=False,
        comments_analysis_enabled=False,
    )

    asyncio.run(
        notifier.transcript_ready(
            100,
            TranscriptId(UUID("50000000-0000-4000-8000-000000000001")),
        )
    )
    asyncio.run(
        notifier.comments_ready(
            100,
            ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
            translated=False,
        )
    )

    bot.send_message.assert_not_awaited()


def test_text_export_menu_and_selection_are_friendly(monkeypatch) -> None:
    monkeypatch.setattr(transcription_router, "Message", SimpleNamespace)
    subject_id = UUID("50000000-0000-4000-8000-000000000001")
    gateway = ExportGateway()
    telegram_message = SimpleNamespace(answer=AsyncMock())

    async def scenario() -> None:
        menu = SimpleNamespace(
            id="callback-menu",
            data=encode_text_export_callback(
                TextExportCallback(
                    TextExportCallbackAction.MENU,
                    TextExportSubject.TRANSCRIPT,
                    subject_id,
                )
            ),
            answer=AsyncMock(),
            message=telegram_message,
        )
        pdf = SimpleNamespace(
            id="callback-pdf",
            data=encode_text_export_callback(
                TextExportCallback(
                    TextExportCallbackAction.PDF,
                    TextExportSubject.TRANSCRIPT,
                    subject_id,
                )
            ),
            answer=AsyncMock(),
            message=telegram_message,
        )
        await handle_text_export_callback(menu, gateway, UserId(42), ChatId(100))
        await handle_text_export_callback(pdf, gateway, UserId(42), ChatId(100))

    asyncio.run(scenario())

    keyboard = text_export_keyboard(TextExportSubject.TRANSCRIPT, subject_id)
    assert [[button.text for button in row] for row in keyboard.inline_keyboard] == [
        ["📄 PDF", "📝 DOCX"],
        ["📃 TXT", "⌨️ Markdown"],
    ]
    assert gateway.calls[0][0][0] is TextExportSubject.TRANSCRIPT
    assert gateway.calls[0][0][2] is TextExportFormat.PDF
    assert telegram_message.answer.await_count == 2


@pytest.mark.parametrize(
    "payload",
    (
        "e:1:pdf:t:not-base64!",
        "e:1:unknown:t:AAAAAAAAAAAAAAAAAAAAAA",
        "e:2:pdf:t:AAAAAAAAAAAAAAAAAAAAAA",
    ),
)
def test_text_export_callback_rejects_malformed_payload(payload: str) -> None:
    with pytest.raises(ValidationError):
        decode_text_export_callback(payload)
