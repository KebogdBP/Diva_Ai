from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.durable_jobs import (
    ClaimPolicy,
    DurableJobService,
    FailureDisposition,
    RetryPolicy,
)
from diva.core.capabilities import ResourceClass
from diva.core.errors import (
    ConflictError,
    LimitExceededError,
    MediaVerificationRequiredError,
    NotFoundError,
    TemporaryUnavailableError,
    ValidationError,
)
from diva.core.identifiers import JobId, OperationId, UserId
from diva.core.jobs import Job, JobLease, JobStatus
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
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
        self.value = 100

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


def setup_service(tmp_path: Path):
    database = tmp_path / "durable-service.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    clock = Clock()
    service = DurableJobService(lambda: SQLiteUnitOfWork(factory), clock, Ids())
    return service, factory, clock


def operation(suffix: int = 1) -> Operation:
    return Operation.create(
        operation_id=OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=UserId(42),
        capability_id="video.convert",
        idempotency_key=f"job:{suffix}",
        now=NOW,
    )


def job(parent: Operation, suffix: int = 1, *, max_attempts: int = 3) -> Job:
    return Job.create(
        job_id=JobId(UUID(f"10000000-0000-4000-8000-{suffix:012d}")),
        operation_id=parent.id,
        resource_class=ResourceClass.CPU_MEDIA,
        queue="default",
        max_attempts=max_attempts,
        payload={"handler": "video.convert"},
        now=NOW,
    )


def add_operation(factory, parent: Operation) -> None:
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(parent)
        unit_of_work.commit()


def policy() -> ClaimPolicy:
    return ClaimPolicy(timedelta(seconds=30), 1, {ResourceClass.CPU_MEDIA: 1})


def enqueue(service: DurableJobService, factory, suffix: int = 1, *, max_attempts: int = 3) -> Job:
    parent = operation(suffix)
    add_operation(factory, parent)
    item = job(parent, suffix, max_attempts=max_attempts)
    service.enqueue(item)
    return item


def test_enqueue_claim_heartbeat_and_success_are_atomic(tmp_path: Path) -> None:
    service, factory, clock = setup_service(tmp_path)
    queued = enqueue(service, factory)

    lease = service.claim("default", "worker-1", policy())
    assert lease is not None and lease.job.attempt == 1
    clock.advance(timedelta(seconds=10))
    renewed = service.heartbeat(lease, lease_for=timedelta(seconds=30))
    succeeded = service.succeed(renewed)

    assert succeeded.status is JobStatus.SUCCEEDED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.jobs.get(queued.id)
        parent = unit_of_work.operations.get(queued.operation_id)
        events = unit_of_work.operation_events.list_for_operation(queued.operation_id)
        assert unit_of_work.jobs.get_lease(queued.id) is None
    assert stored is not None and stored.status is JobStatus.SUCCEEDED
    assert parent is not None and parent.status is OperationStatus.SUCCEEDED
    assert [event.event_type for event in events] == [
        "job.enqueued",
        "job.claimed",
        "job.succeeded",
    ]


def test_retryable_failure_backs_off_then_nonretryable_failure_terminates(
    tmp_path: Path,
) -> None:
    service, factory, clock = setup_service(tmp_path)
    queued = enqueue(service, factory)
    first = service.claim("default", "worker-1", policy())
    assert first is not None

    assert service.fail(first, TemporaryUnavailableError()) is FailureDisposition.RETRY_SCHEDULED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        retry = unit_of_work.jobs.get(queued.id)
        parent = unit_of_work.operations.get(queued.operation_id)
    assert retry is not None and retry.status is JobStatus.QUEUED
    assert retry.available_at == NOW + timedelta(seconds=5)
    assert parent is not None and parent.status is OperationStatus.RUNNING
    assert service.claim("default", "worker-2", policy()) is None

    clock.advance(timedelta(seconds=5))
    second = service.claim("default", "worker-2", policy())
    assert second is not None and second.job.attempt == 2
    assert service.fail(second, ValidationError("bad")) is FailureDisposition.FAILED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        failed = unit_of_work.jobs.get(queued.id)
        parent = unit_of_work.operations.get(queued.operation_id)
    assert failed is not None and failed.error_code == "validation"
    assert parent is not None and parent.status is OperationStatus.FAILED


def test_retryable_failure_exhaustion_enters_failed_state(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory, max_attempts=1)
    lease = service.claim("default", "worker", policy())
    assert lease is not None

    assert service.fail(lease, TemporaryUnavailableError()) is FailureDisposition.FAILED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        failed = unit_of_work.jobs.get(queued.id)
    assert failed is not None and failed.status is JobStatus.FAILED


def test_media_verification_is_saved_and_not_retried(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory)
    lease = service.claim("default", "worker", policy())
    assert lease is not None
    assert service.fail(lease, MediaVerificationRequiredError()) is FailureDisposition.FAILED

    with SQLiteUnitOfWork(factory) as unit_of_work:
        failed = unit_of_work.jobs.get(queued.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.attempt == 1
    assert failed.error_code == "media_verification_required"


def test_unexpected_failure_is_internal_and_not_retried(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory)
    lease = service.claim("default", "worker", policy())
    assert lease is not None
    assert service.fail(lease, RuntimeError("secret")) is FailureDisposition.FAILED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        failed = unit_of_work.jobs.get(queued.id)
    assert failed is not None and failed.error_code == "internal"


def test_recovery_requeues_lost_worker_and_fails_exhausted_job(tmp_path: Path) -> None:
    service, factory, clock = setup_service(tmp_path)
    retry_job = enqueue(service, factory, 1)
    exhausted_job = enqueue(service, factory, 2, max_attempts=1)
    first = service.claim("default", "worker-1", policy())
    assert first is not None and first.job.id == retry_job.id
    second_policy = ClaimPolicy(timedelta(seconds=30), 2, {ResourceClass.CPU_MEDIA: 2})
    second = service.claim("default", "worker-2", second_policy)
    assert second is not None and second.job.id == exhausted_job.id

    clock.advance(timedelta(seconds=30))
    recovered = service.recover_expired()
    assert recovered == (retry_job.id, exhausted_job.id)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        retry = unit_of_work.jobs.get(retry_job.id)
        failed = unit_of_work.jobs.get(exhausted_job.id)
        failed_parent = unit_of_work.operations.get(exhausted_job.operation_id)
    assert retry is not None and retry.status is JobStatus.QUEUED
    assert failed is not None and failed.status is JobStatus.FAILED
    assert failed_parent is not None and failed_parent.status is OperationStatus.FAILED


def test_cancel_handles_queued_running_duplicate_missing_and_terminal(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory, 1)
    cancelled = service.cancel(queued.id)
    assert cancelled.status is JobStatus.CANCELLED
    assert service.cancel(queued.id) == cancelled

    running_job = enqueue(service, factory, 2)
    lease = service.claim("default", "worker", policy())
    assert lease is not None and lease.job.id == running_job.id
    assert service.cancel(running_job.id).status is JobStatus.CANCELLED
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.jobs.get_lease(running_job.id) is None

    missing = JobId(UUID("10000000-0000-4000-8000-999999999999"))
    with pytest.raises(NotFoundError):
        service.cancel(missing)

    terminal_job = enqueue(service, factory, 3)
    terminal_lease = service.claim("default", "worker", policy())
    assert terminal_lease is not None
    service.succeed(terminal_lease)
    with pytest.raises(ConflictError):
        service.cancel(terminal_job.id)


def test_observation_exposes_stage_attempt_and_age(tmp_path: Path) -> None:
    service, factory, clock = setup_service(tmp_path)
    queued = enqueue(service, factory)
    clock.advance(timedelta(seconds=2))
    observations = service.observe()

    assert len(observations) == 1
    assert observations[0].job_id == queued.id
    assert observations[0].status is JobStatus.QUEUED
    assert observations[0].attempt == 0
    assert observations[0].age_ms == 2000


def test_service_rejects_missing_parent_wrong_parent_state_and_stale_lease(
    tmp_path: Path,
) -> None:
    service, factory, _ = setup_service(tmp_path)
    parent = operation()
    with pytest.raises(NotFoundError):
        service.enqueue(job(parent))

    add_operation(factory, parent)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        queued_parent = parent.transition_to(OperationStatus.QUEUED, at=NOW)
        unit_of_work.operations.save(queued_parent, expected_updated_at=parent.updated_at)
        unit_of_work.commit()
    with pytest.raises(ConflictError, match="pending"):
        service.enqueue(job(parent))

    other = operation(2)
    add_operation(factory, other)
    item = job(other, 2)
    service.enqueue(item)
    lease = service.claim("default", "worker-1", policy())
    assert lease is not None
    stale = JobLease.create(
        lease.job,
        worker_id="worker-2",
        at=NOW,
        lease_for=timedelta(seconds=30),
    )
    with pytest.raises(ConflictError, match="another worker"):
        service.succeed(stale)
    service.cancel(item.id)
    with pytest.raises(NotFoundError, match="lease"):
        service.succeed(lease)


@pytest.mark.parametrize(
    "build",
    [
        lambda: RetryPolicy(timedelta(0), timedelta(seconds=1)),
        lambda: RetryPolicy(timedelta(seconds=2), timedelta(seconds=1)),
        lambda: ClaimPolicy(timedelta(0), 1, {ResourceClass.CPU_MEDIA: 1}),
        lambda: ClaimPolicy(timedelta(seconds=1), 0, {ResourceClass.CPU_MEDIA: 1}),
        lambda: ClaimPolicy(timedelta(seconds=1), 1, {}),
        lambda: ClaimPolicy(timedelta(seconds=1), 1, {ResourceClass.CPU_MEDIA: 0}),
    ],
)
def test_durable_policies_validate_configuration(build) -> None:
    with pytest.raises(ValidationError):
        build()


def test_retry_policy_is_exponential_and_capped() -> None:
    retry = RetryPolicy(timedelta(seconds=2), timedelta(seconds=5))
    assert [retry.delay_for(attempt) for attempt in (1, 2, 3, 4)] == [
        timedelta(seconds=2),
        timedelta(seconds=4),
        timedelta(seconds=5),
        timedelta(seconds=5),
    ]
    for value in (0, -1, True):
        with pytest.raises(ValidationError):
            retry.delay_for(value)


def test_enqueue_operation_rejects_mismatch_and_duplicate_without_job(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    parent = operation(1)
    other = operation(2)
    with pytest.raises(ValidationError, match="belong"):
        service.enqueue_operation(parent, job(other, 2))

    add_operation(factory, parent)
    with pytest.raises(ConflictError, match="no durable job"):
        service.enqueue_operation(parent, job(parent))


def test_enqueue_operation_bounds_per_user_backlog_but_allows_duplicate(tmp_path: Path) -> None:
    _, factory, clock = setup_service(tmp_path)
    service = DurableJobService(
        lambda: SQLiteUnitOfWork(factory),
        clock,
        Ids(),
        max_unfinished_per_user=1,
    )
    first = operation(1)
    queued, created = service.enqueue_operation(first, job(first, 1))

    assert created is True
    duplicate, duplicate_created = service.enqueue_operation(first, job(first, 2))
    assert duplicate == queued
    assert duplicate_created is False
    second = operation(2)
    with pytest.raises(LimitExceededError, match="unfinished"):
        service.enqueue_operation(second, job(second, 2))


@pytest.mark.parametrize("value", [0, -1, True])
def test_durable_service_validates_backlog_limit(tmp_path: Path, value: int) -> None:
    _, factory, clock = setup_service(tmp_path)
    with pytest.raises(ValidationError, match="unfinished operation limit"):
        DurableJobService(
            lambda: SQLiteUnitOfWork(factory),
            clock,
            Ids(),
            max_unfinished_per_user=value,
        )


def test_claim_rejects_job_whose_operation_became_terminal(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        parent = unit_of_work.operations.get(queued.operation_id)
        assert parent is not None
        cancelled = parent.transition_to(OperationStatus.CANCELLED, at=NOW)
        unit_of_work.operations.save(cancelled, expected_updated_at=parent.updated_at)
        unit_of_work.commit()

    with pytest.raises(ConflictError, match="not executable"):
        service.claim("default", "worker", policy())
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.jobs.get(queued.id)
    assert stored is not None and stored.status is JobStatus.QUEUED


def test_success_rejects_incompatible_terminal_operation(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    queued = enqueue(service, factory)
    lease = service.claim("default", "worker", policy())
    assert lease is not None
    with SQLiteUnitOfWork(factory) as unit_of_work:
        parent = unit_of_work.operations.get(queued.operation_id)
        assert parent is not None
        failed = parent.transition_to(OperationStatus.FAILED, at=NOW)
        unit_of_work.operations.save(failed, expected_updated_at=parent.updated_at)
        unit_of_work.commit()

    with pytest.raises(ConflictError, match="not running"):
        service.succeed(lease)


def test_terminal_operation_is_not_rewritten_by_job_failure_cancel_or_recovery(
    tmp_path: Path,
) -> None:
    service, factory, clock = setup_service(tmp_path)

    failed_job = enqueue(service, factory, 1, max_attempts=1)
    failed_lease = service.claim("default", "worker-1", policy())
    assert failed_lease is not None
    with SQLiteUnitOfWork(factory) as unit_of_work:
        parent = unit_of_work.operations.get(failed_job.operation_id)
        assert parent is not None
        terminal = parent.transition_to(OperationStatus.FAILED, at=NOW)
        unit_of_work.operations.save(terminal, expected_updated_at=parent.updated_at)
        unit_of_work.commit()
    assert service.fail(failed_lease, ValidationError()) is FailureDisposition.FAILED

    cancelled_job = enqueue(service, factory, 2)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        parent = unit_of_work.operations.get(cancelled_job.operation_id)
        assert parent is not None
        terminal = parent.transition_to(OperationStatus.CANCELLED, at=NOW)
        unit_of_work.operations.save(terminal, expected_updated_at=parent.updated_at)
        unit_of_work.commit()
    assert service.cancel(cancelled_job.id).status is JobStatus.CANCELLED

    recovered_job = enqueue(service, factory, 3, max_attempts=1)
    recovered_lease = service.claim("default", "worker-3", policy())
    assert recovered_lease is not None
    with SQLiteUnitOfWork(factory) as unit_of_work:
        parent = unit_of_work.operations.get(recovered_job.operation_id)
        assert parent is not None
        terminal = parent.transition_to(OperationStatus.FAILED, at=NOW)
        unit_of_work.operations.save(terminal, expected_updated_at=parent.updated_at)
        unit_of_work.commit()
    clock.advance(timedelta(seconds=30))
    assert service.recover_expired() == (recovered_job.id,)
