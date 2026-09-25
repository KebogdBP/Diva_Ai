from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from aiogram.dispatcher.event.handler import FilterObject

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, OperationId, TranscriptId, UserId
from diva.intelligence.durable_knowledge import KnowledgeActionResult
from diva.intelligence.language import SummaryStyle
from diva.interfaces.telegram.callback_codec import (
    KnowledgeCallback,
    KnowledgeCallbackAction,
    encode_knowledge_callback,
)
from diva.interfaces.telegram.knowledge_router import (
    KnowledgeQuestionSessions,
    PendingQuestionFilter,
    build_knowledge_router,
    handle_answer,
    handle_chapters,
    handle_knowledge_callback,
    handle_pending_question,
    handle_summary,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class Gateway:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    async def summarize(self, *args, **kwargs):
        self.calls.append(("summary", args, kwargs))
        return _result()

    async def chapters(self, *args, **kwargs):
        self.calls.append(("chapters", args, kwargs))
        return _result()

    async def answer(self, *args, **kwargs):
        self.calls.append(("answer", args, kwargs))
        return _result()


def _result() -> KnowledgeActionResult:
    return KnowledgeActionResult(
        OperationId(UUID("30000000-0000-4000-8000-000000000001")), False, True
    )


def _message(text: str):
    return SimpleNamespace(text=text, message_id=7, answer=AsyncMock())


def test_knowledge_commands_parse_and_enqueue() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    gateway = Gateway()
    summary = _message(f"/summary {transcript_id} meeting")
    chapters = _message(f"/chapters {transcript_id}")
    answer = _message(f"/ask {transcript_id} What happened next?")

    asyncio.run(handle_summary(summary, gateway, UserId(42), ChatId(100)))
    asyncio.run(handle_chapters(chapters, gateway, UserId(42), ChatId(100)))
    asyncio.run(handle_answer(answer, gateway, UserId(42), ChatId(100)))

    assert gateway.calls[0][1] == (transcript_id, SummaryStyle.MEETING)
    assert gateway.calls[2][1] == (transcript_id, "What happened next?")
    assert all(call[2]["owner_user_id"] == UserId(42) for call in gateway.calls)
    assert all(
        str(call[2]["idempotency_key"]).startswith("telegram:100:7") for call in gateway.calls
    )
    summary.answer.assert_awaited_once()


@pytest.mark.parametrize(
    ("handler", "text"),
    [
        (handle_summary, "/summary"),
        (handle_summary, "/summary not-a-uuid unknown"),
        (handle_chapters, "/chapters"),
        (handle_answer, "/ask not-a-uuid"),
    ],
)
def test_knowledge_commands_reject_malformed_input(handler, text: str) -> None:
    with pytest.raises(ValidationError):
        asyncio.run(handler(_message(text), Gateway(), UserId(1), ChatId(1)))


def test_knowledge_router_registers_three_guarded_commands() -> None:
    router = build_knowledge_router(Gateway(), RussianPresenter())

    assert router.name == "knowledge"
    assert len(router.message.handlers) == 4
    assert len(router.callback_query.handlers) == 1


def test_knowledge_callback_enqueues_summary_and_starts_question(monkeypatch) -> None:
    from diva.interfaces.telegram import knowledge_router

    monkeypatch.setattr(knowledge_router, "Message", SimpleNamespace)
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    gateway = Gateway()
    sessions = KnowledgeQuestionSessions()
    telegram_message = SimpleNamespace(answer=AsyncMock())

    async def scenario() -> None:
        summary = SimpleNamespace(
            id="callback-summary",
            data=encode_knowledge_callback(
                KnowledgeCallback(KnowledgeCallbackAction.SUMMARY, transcript_id)
            ),
            answer=AsyncMock(),
            message=telegram_message,
        )
        question = SimpleNamespace(
            id="callback-question",
            data=encode_knowledge_callback(
                KnowledgeCallback(KnowledgeCallbackAction.QUESTION, transcript_id)
            ),
            answer=AsyncMock(),
            message=telegram_message,
        )
        await handle_knowledge_callback(summary, gateway, sessions, UserId(42), ChatId(100))
        await handle_knowledge_callback(question, gateway, sessions, UserId(42), ChatId(100))

    asyncio.run(scenario())

    assert gateway.calls[0][0] == "summary"
    assert sessions.pending(UserId(42), ChatId(100))
    assert telegram_message.answer.await_count == 2


def test_pending_question_uses_saved_transcript() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    sessions = KnowledgeQuestionSessions()
    sessions.begin(UserId(42), ChatId(100), transcript_id)
    gateway = Gateway()
    item = _message("What happened?")

    asyncio.run(handle_pending_question(item, gateway, sessions, UserId(42), ChatId(100)))

    assert gateway.calls[0][0] == "answer"
    assert gateway.calls[0][1] == (transcript_id, "What happened?")
    assert sessions.pending(UserId(42), ChatId(100))


def test_pending_question_filter_is_awaited_and_ignores_regular_links() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    sessions = KnowledgeQuestionSessions()
    pending_filter = PendingQuestionFilter(sessions)
    link = _message("https://www.youtube.com/watch?v=example")

    assert FilterObject(callback=pending_filter).awaitable
    assert not asyncio.run(pending_filter(link, UserId(42), ChatId(100)))

    sessions.begin(UserId(42), ChatId(100), transcript_id)

    assert not asyncio.run(pending_filter(link, UserId(42), ChatId(100)))
