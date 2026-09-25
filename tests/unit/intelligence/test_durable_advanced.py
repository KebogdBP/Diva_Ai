# ruff: noqa: RUF001
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import ResourceClass
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation
from diva.intelligence.document_ai import (
    CommentAnalysis,
    CommentAnswer,
    CommentSummary,
    DocumentUnderstanding,
    OCRPage,
    OCRResult,
)
from diva.intelligence.durable_advanced import (
    AdvancedTask,
    DurableAdvancedService,
    _payload,
    _render_popular_comments,
)
from diva.intelligence.language import ModelUsage

NOW = datetime(2026, 9, 24, 19, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("10000000-0000-4000-8000-000000000001"))
ARTIFACT_ID = ArtifactId(UUID("20000000-0000-4000-8000-000000000001"))


class OCR:
    provider_id = "local"

    async def recognize(self, artifact: Artifact) -> OCRResult:
        return OCRResult((OCRPage(1, "Invoice 42"),), "local", "fixture", 1, 0)


class Usage:
    def __init__(self) -> None:
        self.records = []

    def record(self, record):
        self.records.append(record)
        return record, True


class Documents:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def understand(self, document):
        self.calls.append("understand")
        return DocumentUnderstanding(
            "Overview",
            ("Point",),
            (),
            "provider",
            "model",
            "v1",
            ModelUsage.empty(),
        )

    async def analyze_comments(self, document):
        self.calls.append("analyze")
        return CommentAnalysis(
            "Overview",
            ("Theme",),
            ("Positive",),
            ("Negative",),
            ("Disputed",),
            ("Signal",),
            "provider",
            "model",
            "v1",
            ModelUsage.empty(),
        )

    async def summarize_comments(self, document):
        self.calls.append("summary")
        return CommentSummary(
            "Whole discussion",
            ("Agreement",),
            ("Disagreement",),
            "Positive",
            "provider",
            "model",
            "v1",
            ModelUsage.empty(),
        )

    async def answer_comments(self, document, question):
        self.calls.append(f"answer:{question}")
        return CommentAnswer(
            "Grounded answer",
            ("Evidence",),
            "provider",
            "model",
            "v1",
            ModelUsage.empty(),
        )


def operation() -> Operation:
    return Operation.create(
        operation_id=OPERATION_ID,
        owner_user_id=UserId(42),
        capability_id="advanced.ocr",
        idempotency_key="advanced:1",
        now=NOW,
    )


def artifact() -> Artifact:
    return Artifact(
        ARTIFACT_ID,
        OPERATION_ID,
        UserId(42),
        ArtifactKind.DOCUMENT,
        ArtifactRole.INPUT,
        "workspaces/42/op/artifacts/input",
        "invoice.pdf",
        "application/pdf",
        10,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


def service(usage: Usage, documents=None) -> DurableAdvancedService:
    unused = cast(Any, None)
    return DurableAdvancedService(
        unused,
        unused,
        unused,
        usage,  # type: ignore[arg-type]
        OCR(),
        documents,
        None,
        unused,
        unused,
        unused,
        unused,
        unused,
        unused,
        lambda: UUID("30000000-0000-4000-8000-000000000001"),
    )


def test_ocr_generation_renders_pages_and_records_operation_cost() -> None:
    usage = Usage()
    filename, mime_type, content = asyncio.run(
        service(usage)._generate(operation(), AdvancedTask.OCR, (artifact(),), "")
    )

    assert (filename, mime_type) == ("ocr.txt", "text/plain")
    assert b"Invoice 42" in content
    assert len(usage.records) == 1
    assert usage.records[0].operation_id == OPERATION_ID
    assert usage.records[0].usage_key == f"ocr:{ARTIFACT_ID}"
    assert usage.records[0].cost_microunits == 0


def test_durable_payload_round_trips_and_rejects_wrong_arity() -> None:
    job = Job.create(
        job_id=JobId(UUID("40000000-0000-4000-8000-000000000001")),
        operation_id=OPERATION_ID,
        resource_class=ResourceClass.EXTERNAL_AI,
        queue="external_ai",
        max_attempts=3,
        payload={
            "handler": "advanced",
            "task": "ocr",
            "artifact_ids": str(ARTIFACT_ID),
            "argument": "",
            "owner_user_id": "42",
            "chat_id": "100",
        },
        now=NOW,
    )
    assert _payload(job) == (AdvancedTask.OCR, (ARTIFACT_ID,), "", UserId(42), 100)

    invalid = Job.create(
        job_id=JobId(UUID("40000000-0000-4000-8000-000000000002")),
        operation_id=OPERATION_ID,
        resource_class=ResourceClass.EXTERNAL_AI,
        queue="external_ai",
        max_attempts=3,
        payload={
            "handler": "advanced",
            "task": "compare",
            "artifact_ids": str(ARTIFACT_ID),
            "argument": "",
            "owner_user_id": "42",
            "chat_id": "100",
        },
        now=NOW,
    )
    with pytest.raises(ValidationError, match="requires 2"):
        _payload(invalid)


def test_popular_comments_are_ranked_by_likes_without_model_output() -> None:
    result = OCRResult(
        (
            OCRPage(
                1,
                "Alice · 👍 3\nUseful video\n\n---\n\n"
                "Bob · 👍 42\nBest review\n\n---\n\n"
                "Carol · 👍 10\nThank you",
            ),
        ),
        "local",
        "utf8",
        1,
        0,
    )

    rendered = _render_popular_comments(result)

    assert rendered.index("Bob") < rendered.index("Carol") < rendered.index("Alice")
    assert "👍 42" in rendered


@pytest.mark.parametrize(
    ("task", "argument", "expected_call", "expected_text"),
    [
        (AdvancedTask.UNDERSTAND, "", "understand", "Что я поняла"),
        (AdvancedTask.COMMENTS_ANALYZE, "", "analyze", "Анализ мнений"),
        (AdvancedTask.COMMENTS_SUMMARIZE, "", "summary", "О чём весь разговор"),
        (
            AdvancedTask.COMMENTS_ANSWER,
            "What is praised?",
            "answer:What is praised?",
            "Мой ответ по комментариям",
        ),
    ],
)
def test_document_and_comment_results_are_readable_text(
    task,
    argument,
    expected_call,
    expected_text,
) -> None:
    usage = Usage()
    documents = Documents()

    filename, mime_type, content = asyncio.run(
        service(usage, documents)._generate(operation(), task, (artifact(),), argument)
    )

    assert filename.endswith(".txt")
    assert mime_type == "text/plain"
    assert expected_text in content.decode()
    assert not content.lstrip().startswith(b"{")
    assert documents.calls == [expected_call]
    assert len(usage.records) == 2


def test_popular_comment_task_is_local_and_still_returns_chat_text() -> None:
    usage = Usage()
    documents = Documents()

    filename, mime_type, content = asyncio.run(
        service(usage, documents)._generate(
            operation(),
            AdvancedTask.COMMENTS_POPULAR,
            (artifact(),),
            "",
        )
    )

    assert (filename, mime_type) == ("popular-comments.txt", "text/plain")
    assert "не нашла" in content.decode()
    assert documents.calls == []
    assert len(usage.records) == 1
