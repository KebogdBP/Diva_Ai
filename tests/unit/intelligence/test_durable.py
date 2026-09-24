from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import DeliveryReceipt
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import (
    CapabilityDisabledError,
    TemporaryUnavailableError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.intelligence.durable import DurableTranscriptionService, QueuedTranscriptions
from diva.intelligence.exports import TranscriptExport, TranscriptExportFormat
from diva.modules.transcript.manifest import transcript_capabilities

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 13, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 100

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Transcription:
    def __init__(self) -> None:
        self.calls = []

    async def create(self, artifact_id, **kwargs):
        self.calls.append((artifact_id, kwargs))
        return SimpleNamespace(transcript=object(), cached=False)


class Exporter:
    def __init__(self) -> None:
        self.calls = []

    def render(self, transcript, output):
        self.calls.append((transcript, output))
        return TranscriptExport(f"transcript.{output.value}", "text/plain", b"hello transcript")


class Delivery:
    def __init__(self, *, fail_once: bool = False) -> None:
        self.fail_once = fail_once
        self.calls = []

    async def deliver(self, artifact, target):
        self.calls.append((artifact, target))
        if self.fail_once:
            self.fail_once = False
            raise TemporaryUnavailableError("retry")
        return DeliveryReceipt("message-1", False)


def setup(tmp_path: Path, *, enabled: bool = True, kind: ArtifactKind = ArtifactKind.AUDIO):
    database = tmp_path / "db.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    source_operation = Operation.create(
        operation_id=OperationId(UUID("10000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="file.intake",
        idempotency_key="source",
        now=NOW,
    )
    artifact = Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
        source_operation.id,
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        f"workspaces/42/{source_operation.id}/artifacts/input",
        "input.mp3",
        "audio/mpeg",
        100,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(source_operation)
        unit_of_work.artifacts.add(artifact)
        unit_of_work.commit()
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), Ids())
    transcription = Transcription()
    exporter = Exporter()
    delivery = Delivery()
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        FilesystemArtifactStore(tmp_path / "artifacts"),
        MagicMimeDetector(),
        Clock(),
        Ids(),
    )
    service = DurableTranscriptionService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        transcription,  # type: ignore[arg-type]
        exporter,  # type: ignore[arg-type]
        intake,
        delivery,
        CapabilityRegistry(transcript_capabilities(enabled=enabled)),
        IntakePolicy(1_000, 0, timedelta(hours=1), frozenset({"text/plain"})),
        Clock(),
        Ids(),
        model="whisper-1",
    )
    return factory, jobs, service, transcription, exporter, delivery, artifact


def claim(jobs: DurableJobService):
    lease = jobs.claim(
        "external_ai",
        "worker",
        ClaimPolicy(timedelta(minutes=1), 1, {ResourceClass.EXTERNAL_AI: 1}),
    )
    assert lease is not None
    return lease


def test_durable_transcription_exports_delivers_and_finishes(tmp_path: Path) -> None:
    factory, jobs, service, transcription, exporter, delivery, artifact = setup(tmp_path)
    gateway = QueuedTranscriptions(service)
    result = asyncio.run(
        gateway.execute(
            artifact.id,
            TranscriptExportFormat.SRT,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:1",
        )
    )
    duplicate = asyncio.run(
        gateway.execute(
            artifact.id,
            TranscriptExportFormat.SRT,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:1",
        )
    )
    assert result.queued and not result.duplicate
    assert duplicate.duplicate and duplicate.operation_id == result.operation_id

    lease = claim(jobs)
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)

    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(result.operation_id)
        artifacts = unit_of_work.artifacts.list_for_operation(result.operation_id)
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED
    assert len(artifacts) == 1 and artifacts[0].role is ArtifactRole.RESULT
    assert len(transcription.calls) == len(exporter.calls) == len(delivery.calls) == 1


def test_delivery_retry_reuses_persisted_export(tmp_path: Path) -> None:
    factory, jobs, service, transcription, exporter, delivery, artifact = setup(tmp_path)
    delivery.fail_once = True
    result = asyncio.run(
        service.enqueue(
            artifact.id,
            TranscriptExportFormat.TXT,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:retry",
        )
    )
    lease = claim(jobs)
    with pytest.raises(TemporaryUnavailableError):
        asyncio.run(service.handle(lease.job))
    jobs.fail(lease, TemporaryUnavailableError("retry"))

    asyncio.run(service.handle(lease.job))
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(result.operation_id)
        artifacts = unit_of_work.artifacts.list_for_operation(result.operation_id)
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED
    assert len(artifacts) == 1
    assert len(transcription.calls) == len(exporter.calls) == 1
    assert len(delivery.calls) == 2


def test_transcription_availability_and_enqueue_validation(tmp_path: Path) -> None:
    _, _, disabled, _, _, _, artifact = setup(tmp_path, enabled=False)
    assert not disabled.available(artifact)
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            disabled.enqueue(
                artifact.id,
                TranscriptExportFormat.TXT,
                owner_user_id=UserId(42),
                chat_id=1,
                idempotency_key="disabled",
            )
        )
    with pytest.raises(ValidationError):
        DurableTranscriptionService(  # type: ignore[arg-type]
            None, None, None, None, None, None, None, None, None, None, model=" "
        )
