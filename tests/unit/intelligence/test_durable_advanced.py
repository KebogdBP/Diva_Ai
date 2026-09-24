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
from diva.intelligence.document_ai import OCRPage, OCRResult
from diva.intelligence.durable_advanced import AdvancedTask, DurableAdvancedService, _payload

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


def service(usage: Usage) -> DurableAdvancedService:
    unused = cast(Any, None)
    return DurableAdvancedService(
        unused,
        unused,
        unused,
        usage,  # type: ignore[arg-type]
        OCR(),
        None,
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
