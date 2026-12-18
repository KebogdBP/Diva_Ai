# ruff: noqa: RUF001
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import DeliveryReceipt
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import ForbiddenError, ValidationError
from diva.core.identifiers import (
    ArtifactId,
    JobId,
    OperationId,
    SegmentId,
    TranscriptId,
    UserId,
)
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.intelligence.durable_text_export import (
    DurableTextExportService,
    TextExportGateway,
    TextExportSubject,
    _payload,
)
from diva.intelligence.text_exports import TextDocumentExporter, TextExportFormat
from diva.modules.text.manifest import text_capabilities

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 700

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Delivery:
    def __init__(self) -> None:
        self.calls = []

    async def deliver(self, artifact, target):
        self.calls.append((artifact, target))
        return DeliveryReceipt(f"message-{len(self.calls)}", False)


async def _stored_text(
    store: FilesystemArtifactStore,
    operation: Operation,
    content: bytes,
) -> Artifact:
    workspace = await store.create_workspace(operation.id, operation.owner_user_id)

    async def chunks():
        yield content

    stored = await store.write(workspace, "comments-ru.txt", chunks(), max_bytes=10_000)
    return Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000002")),
        operation.id,
        operation.owner_user_id,
        ArtifactKind.TEXT,
        ArtifactRole.RESULT,
        stored.storage_key,
        "comments-ru.txt",
        "text/plain",
        stored.size_bytes,
        stored.checksum,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


def setup(tmp_path: Path):
    database = tmp_path / "text-export.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    owner = UserId(42)
    source_operation = Operation.create(
        operation_id=OperationId(UUID("10000000-0000-4000-8000-000000000001")),
        owner_user_id=owner,
        capability_id="source.comments",
        idempotency_key="source",
        now=NOW,
    )
    audio = Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
        source_operation.id,
        owner,
        ArtifactKind.AUDIO,
        ArtifactRole.INPUT,
        f"workspaces/{owner}/{source_operation.id}/artifacts/input.mp3",
        "input.mp3",
        "audio/mpeg",
        100,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )
    transcript = Transcript(
        TranscriptId(UUID("50000000-0000-4000-8000-000000000001")),
        source_operation.id,
        audio.id,
        owner,
        audio.checksum,
        "b" * 64,
        TranscriptSource.SUBTITLES,
        "ru",
        "youtube",
        "subtitles",
        2_000,
        2_000,
        0,
        NOW,
        (
            TranscriptSegment(
                SegmentId(UUID("40000000-0000-4000-8000-000000000001")),
                0,
                0,
                2_000,
                "Привет от Diva",
                "Diva",
            ),
        ),
    )
    store = FilesystemArtifactStore(tmp_path / "artifacts")
    comments = asyncio.run(
        _stored_text(
            store,
            source_operation,
            "Анна 👍 5\nОтличное видео! 🔥\nhttps://example.com\n".encode(),
        )
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(source_operation)
        unit_of_work.artifacts.add(audio)
        unit_of_work.artifacts.add(comments)
        unit_of_work.transcripts.add(transcript)
        unit_of_work.commit()
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), Ids())
    delivery = Delivery()
    service = DurableTextExportService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        store,
        TextDocumentExporter(),
        FileIntakeService(
            lambda: SQLiteUnitOfWork(factory),
            store,
            MagicMimeDetector(),
            Clock(),
            Ids(),
        ),
        delivery,
        CapabilityRegistry(text_capabilities(enabled=True)),
        IntakePolicy(
            10_000_000,
            0,
            timedelta(hours=1),
            frozenset({"text/plain", "application/pdf", "application/zip"}),
        ),
        Clock(),
        Ids(),
    )
    return factory, jobs, service, delivery, transcript, comments


def _claim(jobs: DurableJobService):
    lease = jobs.claim(
        "documents_cpu",
        "worker",
        ClaimPolicy(timedelta(minutes=1), 1, {ResourceClass.CPU_DOCUMENTS: 1}),
    )
    assert lease is not None
    return lease


def test_transcript_export_is_durable_idempotent_and_delivered(tmp_path: Path) -> None:
    factory, jobs, service, delivery, transcript, _ = setup(tmp_path)
    gateway = TextExportGateway(service)
    result = asyncio.run(
        gateway.execute(
            TextExportSubject.TRANSCRIPT,
            transcript.id,
            TextExportFormat.PDF,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:export:pdf",
        )
    )
    duplicate = asyncio.run(
        gateway.execute(
            TextExportSubject.TRANSCRIPT,
            transcript.id,
            TextExportFormat.PDF,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:export:pdf",
        )
    )
    lease = _claim(jobs)
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)
    asyncio.run(service.handle(lease.job))

    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(result.operation_id)
        artifacts = unit_of_work.artifacts.list_for_operation(result.operation_id)
    assert duplicate.duplicate and duplicate.operation_id == result.operation_id
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED
    assert len(artifacts) == 1 and artifacts[0].filename == "subtitles.pdf"
    assert delivery.calls[0][1].chat_id == 100


@pytest.mark.parametrize(
    ("output", "filename"),
    [
        (TextExportFormat.TXT, "comments-ru.txt"),
        (TextExportFormat.MARKDOWN, "comments-ru.md"),
        (TextExportFormat.DOCX, "comments-ru.docx"),
    ],
)
def test_comment_exports_preserve_the_saved_thread(
    tmp_path: Path,
    output: TextExportFormat,
    filename: str,
) -> None:
    _, jobs, service, delivery, _, comments = setup(tmp_path)
    result = asyncio.run(
        service.enqueue(
            TextExportSubject.ARTIFACT,
            comments.id,
            output,
            owner_user_id=UserId(42),
            chat_id=200,
            idempotency_key=f"telegram:comments:{output.value}",
        )
    )
    lease = _claim(jobs)
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)

    assert result.queued
    assert delivery.calls[0][0].filename == filename
    assert delivery.calls[0][1].chat_id == 200


def test_text_export_rejects_cross_owner_and_wrong_subject_id(tmp_path: Path) -> None:
    _, _, service, _, transcript, comments = setup(tmp_path)
    with pytest.raises(ForbiddenError):
        asyncio.run(
            service.enqueue(
                TextExportSubject.TRANSCRIPT,
                transcript.id,
                TextExportFormat.TXT,
                owner_user_id=UserId(99),
                chat_id=1,
                idempotency_key="other-owner",
            )
        )

    with pytest.raises(ValidationError, match="chat ID"):
        asyncio.run(
            service.enqueue(
                TextExportSubject.ARTIFACT,
                comments.id,
                TextExportFormat.TXT,
                owner_user_id=UserId(42),
                chat_id=0,
                idempotency_key="missing-chat",
            )
        )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.enqueue(
                TextExportSubject.TRANSCRIPT,
                comments.id,
                TextExportFormat.TXT,
                owner_user_id=UserId(42),
                chat_id=1,
                idempotency_key="wrong-kind",
            )
        )


def test_text_export_payload_rejects_invalid_jobs() -> None:
    operation_id = OperationId(UUID("10000000-0000-4000-8000-000000000001"))

    invalid_subject = Job.create(
        job_id=JobId(UUID("60000000-0000-4000-8000-000000000001")),
        operation_id=operation_id,
        resource_class=ResourceClass.CPU_DOCUMENTS,
        queue="documents_cpu",
        max_attempts=1,
        payload={
            "subject": "unknown",
            "subject_id": "not-an-id",
            "output": "pdf",
            "owner_user_id": "42",
            "chat_id": "100",
        },
        now=NOW,
    )
    zero_chat = Job.create(
        job_id=JobId(UUID("60000000-0000-4000-8000-000000000002")),
        operation_id=operation_id,
        resource_class=ResourceClass.CPU_DOCUMENTS,
        queue="documents_cpu",
        max_attempts=1,
        payload={
            "subject": "t",
            "subject_id": "50000000-0000-4000-8000-000000000001",
            "output": "txt",
            "owner_user_id": "42",
            "chat_id": "0",
        },
        now=NOW,
    )

    with pytest.raises(ValidationError, match="payload"):
        _payload(invalid_subject)
    with pytest.raises(ValidationError, match="payload"):
        _payload(zero_chat)
