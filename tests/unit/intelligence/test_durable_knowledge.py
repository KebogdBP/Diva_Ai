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
from diva.core.errors import CapabilityDisabledError, ForbiddenError, TemporaryUnavailableError
from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.intelligence.durable_knowledge import DurableKnowledgeService, QueuedKnowledge
from diva.intelligence.language import (
    Chapter,
    ChapterResult,
    GroundedAnswer,
    ModelUsage,
    SummaryResult,
    SummaryStyle,
)
from diva.modules.knowledge.manifest import knowledge_capabilities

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


class Knowledge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def summarize(self, transcript, style):
        self.calls.append("summary")
        return SummaryResult(
            transcript.id,
            style,
            "Grounded summary",
            (transcript.segments[0].id,),
            "fake",
            "fake",
            "v1",
            ModelUsage.empty(),
        )

    async def chapters(self, transcript):
        self.calls.append("chapters")
        return ChapterResult(
            transcript.id,
            (Chapter("Chapter", "Details", 0, 1_000, (transcript.segments[0].id,)),),
            "fake",
            "fake",
            "v1",
            ModelUsage.empty(),
        )

    async def answer(self, transcript, question):
        self.calls.append("answer")
        return GroundedAnswer(
            transcript.id,
            question,
            True,
            "Grounded answer",
            (transcript.segments[0].id,),
            "fake",
            "fake",
            "v1",
            ModelUsage.empty(),
        )


class Delivery:
    def __init__(self) -> None:
        self.fail_once = False
        self.calls = []

    async def deliver(self, artifact, target):
        self.calls.append((artifact, target))
        if self.fail_once:
            self.fail_once = False
            raise TemporaryUnavailableError("retry")
        return DeliveryReceipt("message-1", False)


def setup(tmp_path: Path, *, enabled: bool = True):
    database = tmp_path / "knowledge.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    source_operation = Operation.create(
        operation_id=OperationId(UUID("10000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="transcript.create",
        idempotency_key="source",
        now=NOW,
    )
    artifact = Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
        source_operation.id,
        UserId(42),
        ArtifactKind.AUDIO,
        ArtifactRole.INPUT,
        "workspaces/42/source/input.mp3",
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
        artifact.id,
        UserId(42),
        artifact.checksum,
        "b" * 64,
        TranscriptSource.PROVIDER,
        "en",
        "fake",
        "fake",
        1_000,
        1_000,
        0,
        NOW,
        (
            TranscriptSegment(
                SegmentId(UUID("40000000-0000-4000-8000-000000000001")),
                0,
                0,
                1_000,
                "The release succeeded.",
            ),
        ),
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(source_operation)
        unit_of_work.artifacts.add(artifact)
        unit_of_work.transcripts.add(transcript)
        unit_of_work.commit()
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), Ids())
    knowledge = Knowledge()
    delivery = Delivery()
    service = DurableKnowledgeService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        knowledge,  # type: ignore[arg-type]
        FileIntakeService(
            lambda: SQLiteUnitOfWork(factory),
            FilesystemArtifactStore(tmp_path / "artifacts"),
            MagicMimeDetector(),
            Clock(),
            Ids(),
        ),
        delivery,
        CapabilityRegistry(knowledge_capabilities(enabled=enabled)),
        IntakePolicy(10_000, 0, timedelta(hours=1), frozenset({"text/plain"})),
        Clock(),
        Ids(),
    )
    return factory, jobs, service, knowledge, delivery, transcript


def claim(jobs: DurableJobService):
    lease = jobs.claim(
        "external_ai",
        "worker",
        ClaimPolicy(timedelta(minutes=1), 1, {ResourceClass.EXTERNAL_AI: 1}),
    )
    assert lease is not None
    return lease


def test_durable_knowledge_is_idempotent_and_delivers_grounded_result(tmp_path: Path) -> None:
    factory, jobs, service, knowledge, delivery, transcript = setup(tmp_path)
    gateway = QueuedKnowledge(service)
    result = asyncio.run(
        gateway.summarize(
            transcript.id,
            SummaryStyle.SHORT,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:summary",
        )
    )
    duplicate = asyncio.run(
        gateway.summarize(
            transcript.id,
            SummaryStyle.SHORT,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:summary",
        )
    )
    lease = claim(jobs)
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)

    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(result.operation_id)
        artifacts = unit_of_work.artifacts.list_for_operation(result.operation_id)
    assert duplicate.duplicate and duplicate.operation_id == result.operation_id
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED
    assert len(artifacts) == 1 and artifacts[0].role is ArtifactRole.RESULT
    assert knowledge.calls == ["summary"]
    assert len(delivery.calls) == 1


def test_delivery_retry_reuses_persisted_knowledge_result(tmp_path: Path) -> None:
    factory, jobs, service, knowledge, delivery, transcript = setup(tmp_path)
    delivery.fail_once = True
    result = asyncio.run(
        service.enqueue_answer(
            transcript.id,
            "Did it succeed?",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="telegram:answer",
        )
    )
    lease = claim(jobs)
    with pytest.raises(TemporaryUnavailableError):
        asyncio.run(service.handle(lease.job))
    jobs.fail(lease, TemporaryUnavailableError("retry"))
    asyncio.run(service.handle(lease.job))

    with SQLiteUnitOfWork(factory) as unit_of_work:
        artifacts = unit_of_work.artifacts.list_for_operation(result.operation_id)
    assert len(artifacts) == 1
    assert knowledge.calls == ["answer"]
    assert len(delivery.calls) == 2


def test_knowledge_enqueue_enforces_capability_and_transcript_owner(tmp_path: Path) -> None:
    _, _, disabled, _, _, transcript = setup(tmp_path, enabled=False)
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            disabled.enqueue_chapters(
                transcript.id,
                owner_user_id=UserId(42),
                chat_id=1,
                idempotency_key="disabled",
            )
        )
    with pytest.raises(ForbiddenError):
        asyncio.run(
            disabled.enqueue_chapters(
                transcript.id,
                owner_user_id=UserId(99),
                chat_id=1,
                idempotency_key="other-user",
            )
        )
