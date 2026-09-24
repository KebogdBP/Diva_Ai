from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, OperationId, TranscriptId, UserId
from diva.intelligence.durable_knowledge import KnowledgeActionResult
from diva.intelligence.language import SummaryStyle
from diva.interfaces.telegram.knowledge_router import (
    build_knowledge_router,
    handle_answer,
    handle_chapters,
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
    assert len(router.message.handlers) == 3
