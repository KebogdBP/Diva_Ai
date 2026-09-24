from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_worker import DurableJobController, DurableJobWorker
from diva.core.capabilities import ResourceClass
from diva.core.identifiers import JobId, OperationId, UserId
from diva.core.jobs import Job, JobStatus
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 10

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


def test_active_worker_cancellation_persists_job_and_operation_state(tmp_path: Path) -> None:
    database = tmp_path / "worker-cancel.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    service = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), Ids())
    parent = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="video.convert",
        idempotency_key="cancel:1",
        now=NOW,
    )
    queued = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=parent.id,
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=1,
        payload={"handler": "blocking"},
        now=NOW,
    )
    service.enqueue_operation(parent, queued)
    controller = DurableJobController(service)
    started = asyncio.Event()

    async def blocking(job: Job) -> None:
        started.set()
        await asyncio.Event().wait()

    worker = DurableJobWorker(
        service,
        {"blocking": blocking},
        queue="media_cpu",
        worker_id="worker",
        claim_policy=ClaimPolicy(
            timedelta(seconds=30),
            1,
            {ResourceClass.CPU_MEDIA: 1},
        ),
        heartbeat_interval_seconds=5,
        controller=controller,
    )

    async def scenario() -> object:
        task = asyncio.create_task(worker.run_once())
        await started.wait()
        assert await controller.cancel(queued.id)
        return (await asyncio.gather(task, return_exceptions=True))[0]

    outcome = asyncio.run(scenario())
    assert isinstance(outcome, asyncio.CancelledError)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored_job = unit_of_work.jobs.get(queued.id)
        stored_operation = unit_of_work.operations.get(parent.id)
        stored_lease = unit_of_work.jobs.get_lease(queued.id)
    assert stored_job is not None and stored_job.status is JobStatus.CANCELLED
    assert stored_operation is not None and stored_operation.status is OperationStatus.CANCELLED
    assert stored_lease is None
