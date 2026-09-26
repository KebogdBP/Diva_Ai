from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, FailureDisposition
from diva.application.durable_worker import DurableJobController, DurableJobWorker
from diva.core.capabilities import ResourceClass
from diva.core.errors import TemporaryUnavailableError, ValidationError
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job, JobLease

NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)


def lease(*, payload: dict[str, str] | None = None) -> JobLease:
    queued = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="default",
        max_attempts=2,
        payload={"handler": "work"} if payload is None else payload,
        now=NOW,
    )
    return JobLease.create(
        queued.start(at=NOW),
        worker_id="worker-1",
        at=NOW,
        lease_for=timedelta(seconds=30),
    )


class Service:
    def __init__(self, leases=()) -> None:
        self.leases = list(leases)
        self.claims = []
        self.heartbeats = 0
        self.succeeded = []
        self.failed = []
        self.cancelled = []
        self.recoveries = []
        self.recovery_error: BaseException | None = None
        self.claim_error: BaseException | None = None
        self.heartbeat_error: BaseException | None = None
        self.failure_disposition = FailureDisposition.FAILED

    def recover_expired(self, *, limit):
        self.recoveries.append(limit)
        if self.recovery_error is not None:
            error, self.recovery_error = self.recovery_error, None
            raise error
        return ()

    def claim(self, queue, worker_id, policy):
        self.claims.append((queue, worker_id, policy))
        if self.claim_error is not None:
            error, self.claim_error = self.claim_error, None
            raise error
        return self.leases.pop(0) if self.leases else None

    def heartbeat(self, current, *, lease_for):
        self.heartbeats += 1
        if self.heartbeat_error is not None:
            raise self.heartbeat_error
        return current

    def succeed(self, current):
        self.succeeded.append(current)

    def fail(self, current, error):
        self.failed.append((current, error))
        return self.failure_disposition

    def cancel(self, job_id):
        self.cancelled.append(job_id)


class Telemetry:
    def __init__(self) -> None:
        self.job_ids: list[JobId] = []
        self.outcomes: list[str] = []

    @contextmanager
    def execution(self, job: Job) -> Iterator[Telemetry]:
        self.job_ids.append(job.id)
        yield self

    def finish(self, outcome: str) -> None:
        self.outcomes.append(outcome)


def policy() -> ClaimPolicy:
    return ClaimPolicy(timedelta(seconds=30), 1, {ResourceClass.CPU_MEDIA: 1})


def worker(service: Service, handlers=None, **kwargs) -> DurableJobWorker:
    return DurableJobWorker(
        service,  # type: ignore[arg-type]
        {} if handlers is None else handlers,
        queue="default",
        worker_id="worker-1",
        claim_policy=policy(),
        poll_interval_seconds=0.001,
        heartbeat_interval_seconds=0.001,
        **kwargs,
    )


def test_run_once_returns_false_when_queue_is_empty() -> None:
    service = Service()
    assert not asyncio.run(worker(service).run_once())
    assert service.claims[0][0:2] == ("default", "worker-1")


def test_run_once_completes_successful_job() -> None:
    current = lease()
    service = Service((current,))
    calls = []

    async def handler(job: Job) -> None:
        calls.append(job.id)

    telemetry = Telemetry()
    selected = worker(service, {"work": handler}, telemetry=telemetry)
    assert asyncio.run(selected.run_once())
    assert calls == [current.job.id]
    assert service.succeeded == [current]
    assert service.failed == []
    assert selected.active_count == 0
    assert telemetry.job_ids == [current.job.id]
    assert telemetry.outcomes == ["succeeded"]


@pytest.mark.parametrize("payload", [{}, {"handler": "missing"}])
def test_missing_handler_is_recorded_as_job_failure(payload: dict[str, str]) -> None:
    current = lease(payload=payload)
    service = Service((current,))
    assert asyncio.run(worker(service).run_once())
    assert len(service.failed) == 1
    assert isinstance(service.failed[0][1], ValidationError)


def test_handler_failure_is_recorded() -> None:
    current = lease()
    service = Service((current,))

    async def handler(job: Job) -> None:
        raise RuntimeError("failed")

    telemetry = Telemetry()
    asyncio.run(worker(service, {"work": handler}, telemetry=telemetry).run_once())
    assert isinstance(service.failed[0][1], RuntimeError)
    assert telemetry.outcomes == ["failed"]


def test_terminal_failure_notifies_user_but_retry_does_not() -> None:
    async def scenario(disposition: FailureDisposition) -> int:
        current = lease()
        service = Service((current,))
        service.failure_disposition = disposition
        notifications: list[JobId] = []

        async def handler(job: Job) -> None:
            raise RuntimeError("failed")

        async def observe(job: Job, error: BaseException) -> None:
            notifications.append(job.id)

        await worker(
            service,
            {"work": handler},
            failure_observer=observe,
        ).run_once()
        return len(notifications)

    assert asyncio.run(scenario(FailureDisposition.FAILED)) == 1
    assert asyncio.run(scenario(FailureDisposition.RETRY_SCHEDULED)) == 0


def test_worker_heartbeats_while_handler_runs() -> None:
    async def scenario() -> int:
        current = lease()
        service = Service((current,))
        release = asyncio.Event()

        async def handler(job: Job) -> None:
            await release.wait()

        task = asyncio.create_task(worker(service, {"work": handler}).run_once())
        while service.heartbeats < 2:
            await asyncio.sleep(0.001)
        release.set()
        await task
        return service.heartbeats

    assert asyncio.run(scenario()) >= 2


def test_heartbeat_failure_cancels_handler_and_fails_job() -> None:
    async def scenario() -> tuple[bool, BaseException]:
        current = lease()
        service = Service((current,))
        service.heartbeat_error = RuntimeError("lease lost")
        cancelled = False

        async def handler(job: Job) -> None:
            nonlocal cancelled
            try:
                await asyncio.Event().wait()
            finally:
                cancelled = True

        await worker(service, {"work": handler}).run_once()
        return cancelled, service.failed[0][1]

    cancelled, error = asyncio.run(scenario())
    assert cancelled
    assert isinstance(error, RuntimeError)


def test_cancel_active_task_and_queued_job() -> None:
    async def scenario() -> tuple[bool, list[JobId], object]:
        current = lease()
        service = Service((current,))
        started = asyncio.Event()

        async def handler(job: Job) -> None:
            started.set()
            await asyncio.Event().wait()

        selected = worker(service, {"work": handler})
        run = asyncio.create_task(selected.run_once())
        await started.wait()
        active_cancelled = await selected.cancel(current.job.id)
        outcome = await asyncio.gather(run, return_exceptions=True)
        queued_id = JobId(UUID("10000000-0000-4000-8000-000000000099"))
        queued_cancelled = await selected.cancel(queued_id)
        return active_cancelled and queued_cancelled, service.cancelled, outcome[0]

    cancelled, job_ids, outcome = asyncio.run(scenario())
    assert cancelled
    assert job_ids == [lease().job.id, JobId(UUID("10000000-0000-4000-8000-000000000099"))]
    assert isinstance(outcome, asyncio.CancelledError)


def test_run_recovers_then_polls_until_cancelled() -> None:
    async def scenario() -> list[int]:
        service = Service()
        task = asyncio.create_task(worker(service).run())
        while len(service.claims) < 2:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return service.recoveries

    assert asyncio.run(scenario()) == [100]


def test_run_continues_polling_after_completed_job() -> None:
    async def scenario() -> tuple[int, int]:
        service = Service((lease(),))

        async def handler(job: Job) -> None:
            return None

        task = asyncio.create_task(worker(service, {"work": handler}).run())
        while len(service.claims) < 2:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return len(service.succeeded), len(service.claims)

    assert asyncio.run(scenario()) == (1, 2)


@pytest.mark.parametrize("failure_point", ["recovery", "claim"])
def test_run_retries_after_transient_storage_contention(failure_point: str) -> None:
    async def scenario() -> tuple[int, int]:
        service = Service()
        error = TemporaryUnavailableError("database is temporarily busy")
        if failure_point == "recovery":
            service.recovery_error = error
        else:
            service.claim_error = error
        task = asyncio.create_task(worker(service).run())
        while len(service.claims) < 2:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return len(service.recoveries), len(service.claims)

    recoveries, claims = asyncio.run(scenario())
    assert recoveries >= 1
    assert claims >= 2


def test_run_recovers_expired_leases_periodically() -> None:
    async def scenario() -> int:
        service = Service()
        selected = worker(service, recovery_interval_seconds=0.002)
        task = asyncio.create_task(selected.run())
        while len(service.recoveries) < 2:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return len(service.recoveries)

    assert asyncio.run(scenario()) >= 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"queue": ""},
        {"worker_id": ""},
        {"poll_interval_seconds": 0},
        {"heartbeat_interval_seconds": 0},
        {"heartbeat_interval_seconds": 30},
        {"recovery_batch_size": 0},
        {"recovery_batch_size": True},
        {"recovery_interval_seconds": 0},
    ],
)
def test_worker_validates_configuration(overrides: dict[str, object]) -> None:
    values = {
        "queue": "default",
        "worker_id": "worker",
        "claim_policy": policy(),
        "poll_interval_seconds": 1,
        "heartbeat_interval_seconds": 10,
        "recovery_batch_size": 100,
    }
    values.update(overrides)
    with pytest.raises(ValidationError):
        DurableJobWorker(Service(), {}, **values)  # type: ignore[arg-type]


def test_shared_controller_cancels_active_or_persisted_job() -> None:
    async def scenario() -> tuple[bool, bool, list[JobId]]:
        service = Service()
        controller = DurableJobController(service)  # type: ignore[arg-type]
        active_id = lease().job.id
        active = asyncio.create_task(asyncio.Event().wait())
        controller.track(active_id, active)  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="already active"):
            controller.track(active_id, active)  # type: ignore[arg-type]
        active_result = await controller.cancel(active_id)
        other = asyncio.create_task(asyncio.sleep(0))
        controller.untrack(active_id, other)  # type: ignore[arg-type]
        controller.untrack(active_id, active)  # type: ignore[arg-type]
        await asyncio.gather(active, other, return_exceptions=True)
        queued_id = JobId(UUID("10000000-0000-4000-8000-000000000099"))
        queued_result = await controller.cancel(queued_id)
        return active_result, queued_result, service.cancelled

    active, queued, cancelled = asyncio.run(scenario())
    assert active and queued
    assert cancelled == [JobId(UUID("10000000-0000-4000-8000-000000000099"))]


def test_worker_cancel_delegates_to_shared_controller() -> None:
    async def scenario() -> tuple[bool, list[JobId]]:
        service = Service()
        controller = DurableJobController(service)  # type: ignore[arg-type]
        selected = worker(service, controller=controller)
        job_id = JobId(UUID("10000000-0000-4000-8000-000000000098"))
        return await selected.cancel(job_id), service.cancelled

    cancelled, job_ids = asyncio.run(scenario())
    assert cancelled
    assert job_ids == [JobId(UUID("10000000-0000-4000-8000-000000000098"))]
