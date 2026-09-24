"""Durable media retry across processing, persisted result and delivery boundaries."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_media import DurableMediaService
from diva.application.durable_worker import DurableJobWorker
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import DeliveryReceipt, IncomingContent
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import DeliveryError
from diva.core.identifiers import UserId
from diva.core.jobs import JobStatus
from diva.core.operations import OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.resource_limiter import InProcessResourceLimiter
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.modules.audio.manifest import audio_capabilities

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def now(self) -> datetime:
        return self.value

    def advance(self, value: timedelta) -> None:
        self.value += value


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Source:
    def __init__(self) -> None:
        self.opens = 0

    @asynccontextmanager
    async def open(self) -> AsyncIterator[IncomingContent]:
        self.opens += 1

        async def chunks() -> AsyncIterator[bytes]:
            yield b"ID3-durable-audio"

        yield IncomingContent("result.mp3", "audio/mpeg", 17, chunks())


class FailOnceDelivery:
    def __init__(self) -> None:
        self.calls = 0

    async def deliver(self, artifact, target):
        self.calls += 1
        if self.calls == 1:
            raise DeliveryError("temporary Telegram failure")
        return DeliveryReceipt("message-1", False)


def test_retry_resumes_delivery_without_reprocessing_media(tmp_path: Path) -> None:
    database = tmp_path / "diva.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    clock = Clock()
    ids = Ids()
    store = FilesystemArtifactStore(tmp_path / "artifacts")
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        store,
        MagicMimeDetector(),
        clock,
        ids,
    )
    delivery = FailOnceDelivery()
    capabilities = CapabilityRegistry(audio_capabilities(enabled=True))
    workflow = MediaWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        delivery,
        InProcessResourceLimiter({ResourceClass.NETWORK: 1}),
        capabilities,
        clock,
        ids,
    )
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), clock, ids)
    source = Source()

    async def download(url, video_height, audio_bitrate_kbps, time_range, progress):
        return source

    media = DurableMediaService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        workflow,
        {},
        {"audio": download},
        capabilities,
        IntakePolicy(1_000, 0, timedelta(hours=1), frozenset({"audio/mpeg"})),
        clock,
        ids,
    )
    queued = asyncio.run(
        media.enqueue_download(
            "audio",
            "https://example.com/audio",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="durable-download:1",
        )
    )
    worker = DurableJobWorker(
        jobs,
        {"media": media.handle},
        queue="network",
        worker_id="integration-worker",
        claim_policy=ClaimPolicy(
            timedelta(seconds=30),
            1,
            {ResourceClass.NETWORK: 1},
        ),
        heartbeat_interval_seconds=5,
    )

    assert asyncio.run(worker.run_once())
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation_after_failure = unit_of_work.operations.get(queued.operation_id)
        jobs_after_failure = unit_of_work.jobs.list_for_operation(queued.operation_id)
        artifacts_after_failure = unit_of_work.artifacts.list_for_operation(queued.operation_id)
    assert operation_after_failure is not None
    assert operation_after_failure.status is OperationStatus.DELIVERING
    assert jobs_after_failure[0].status is JobStatus.QUEUED
    assert len(artifacts_after_failure) == 1

    clock.advance(timedelta(seconds=5))
    assert asyncio.run(worker.run_once())
    with SQLiteUnitOfWork(factory) as unit_of_work:
        completed_operation = unit_of_work.operations.get(queued.operation_id)
        completed_jobs = unit_of_work.jobs.list_for_operation(queued.operation_id)

    assert completed_operation is not None
    assert completed_operation.status is OperationStatus.SUCCEEDED
    assert completed_jobs[0].status is JobStatus.SUCCEEDED
    assert source.opens == 1
    assert delivery.calls == 2
