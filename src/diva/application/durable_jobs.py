"""Durable SQLite-backed job orchestration with leases, retry and recovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from diva.application.ports.repositories import BillingRepository
from diva.application.ports.transactions import UnitOfWork
from diva.core.capabilities import ResourceClass
from diva.core.errors import (
    ConflictError,
    DivaError,
    ErrorCode,
    LimitExceededError,
    NotFoundError,
    ValidationError,
)
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, JobId, OperationId, UserId, UuidFactory
from diva.core.jobs import Job, JobLease, JobStatus
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class BillingLifecycle(Protocol):
    def queue_priority_in(self, repository: BillingRepository, user_id: UserId) -> int: ...

    def settle_terminal(
        self,
        repository: BillingRepository,
        operation_id: OperationId,
        status: OperationStatus,
    ) -> object | None: ...


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    base_delay: timedelta = timedelta(seconds=5)
    maximum_delay: timedelta = timedelta(minutes=5)

    def __post_init__(self) -> None:
        if self.base_delay <= timedelta(0):
            raise ValidationError("retry base delay must be positive")
        if self.maximum_delay < self.base_delay:
            raise ValidationError("retry maximum delay must not be below base delay")

    def delay_for(self, attempt: int) -> timedelta:
        if isinstance(attempt, bool) or attempt <= 0:
            raise ValidationError("retry attempt must be a positive integer")
        multiplier = 2 ** (attempt - 1)
        delay_seconds = min(
            self.base_delay.total_seconds() * multiplier,
            self.maximum_delay.total_seconds(),
        )
        return timedelta(seconds=delay_seconds)


@dataclass(frozen=True, slots=True)
class ClaimPolicy:
    lease_for: timedelta
    per_user_limit: int
    resource_limits: Mapping[ResourceClass, int]

    def __post_init__(self) -> None:
        if self.lease_for <= timedelta(0):
            raise ValidationError("claim lease duration must be positive")
        if isinstance(self.per_user_limit, bool) or self.per_user_limit <= 0:
            raise ValidationError("claim per-user limit must be a positive integer")
        if not self.resource_limits or any(
            isinstance(value, bool) or value <= 0 for value in self.resource_limits.values()
        ):
            raise ValidationError("claim resource limits must be positive integers")


class FailureDisposition(StrEnum):
    RETRY_SCHEDULED = "retry_scheduled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class QueueObservation:
    job_id: JobId
    status: JobStatus
    attempt: int
    max_attempts: int
    age_ms: int
    available_at: datetime


class DurableJobService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        retry_policy: RetryPolicy = RetryPolicy(),
        billing_lifecycle: BillingLifecycle | None = None,
        max_unfinished_per_user: int = 2,
    ) -> None:
        if isinstance(max_unfinished_per_user, bool) or max_unfinished_per_user <= 0:
            raise ValidationError("unfinished operation limit must be a positive integer")
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._retry_policy = retry_policy
        self._billing_lifecycle = billing_lifecycle
        self._max_unfinished_per_user = max_unfinished_per_user

    def enqueue(self, job: Job) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            operation = self._operation(unit_of_work, job)
            if operation.status is not OperationStatus.PENDING:
                raise ConflictError("durable job requires a pending operation")
            job = self._prioritize(unit_of_work, operation, job)
            queued = operation.transition_to(OperationStatus.QUEUED, at=self._clock.now())
            unit_of_work.jobs.add(job)
            unit_of_work.operations.save(queued, expected_updated_at=operation.updated_at)
            self._event(unit_of_work, job, "job.enqueued", {"queue": job.queue})
            unit_of_work.commit()

    def enqueue_operation(self, operation: Operation, job: Job) -> tuple[Job, bool]:
        if job.operation_id != operation.id:
            raise ValidationError("job must belong to the enqueued operation")
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.operations.get_by_idempotency_key(operation.idempotency_key)
            if existing is not None:
                jobs = unit_of_work.jobs.list_for_operation(existing.id)
                if not jobs:
                    raise ConflictError("duplicate operation has no durable job")
                unit_of_work.commit()
                return jobs[0], False
            unfinished = unit_of_work.operations.list_for_owner(
                operation.owner_user_id,
                limit=self._max_unfinished_per_user,
                unfinished_only=True,
            )
            if len(unfinished) >= self._max_unfinished_per_user:
                raise LimitExceededError("too many unfinished operations for this user")
            persisted, created = unit_of_work.operations.get_or_add(operation)
            if not created:
                jobs = unit_of_work.jobs.list_for_operation(persisted.id)
                if not jobs:
                    raise ConflictError("duplicate operation has no durable job")
                unit_of_work.commit()
                return jobs[0], False
            job = self._prioritize(unit_of_work, persisted, job)
            queued = persisted.transition_to(OperationStatus.QUEUED, at=self._clock.now())
            unit_of_work.jobs.add(job)
            unit_of_work.operations.save(queued, expected_updated_at=persisted.updated_at)
            self._event(unit_of_work, job, "job.enqueued", {"queue": job.queue})
            unit_of_work.commit()
        return job, True

    def claim(self, queue: str, worker_id: str, policy: ClaimPolicy) -> JobLease | None:
        now = self._clock.now()
        with self._unit_of_work_factory() as unit_of_work:
            lease = unit_of_work.jobs.claim_next(
                queue=queue,
                worker_id=worker_id,
                at=now,
                lease_for=policy.lease_for,
                per_user_limit=policy.per_user_limit,
                resource_limits=policy.resource_limits,
            )
            if lease is None:
                unit_of_work.commit()
                return None
            operation = self._operation(unit_of_work, lease.job)
            if operation.status is OperationStatus.QUEUED:
                running = operation.transition_to(OperationStatus.RUNNING, at=now)
                unit_of_work.operations.save(running, expected_updated_at=operation.updated_at)
            elif operation.status not in {OperationStatus.RUNNING, OperationStatus.DELIVERING}:
                raise ConflictError("claimed job operation is not executable")
            self._event(
                unit_of_work,
                lease.job,
                "job.claimed",
                {"worker_id": lease.worker_id, "attempt": lease.job.attempt},
            )
            unit_of_work.commit()
        return lease

    def heartbeat(self, lease: JobLease, *, lease_for: timedelta) -> JobLease:
        with self._unit_of_work_factory() as unit_of_work:
            renewed = unit_of_work.jobs.heartbeat(
                lease.job.id,
                worker_id=lease.worker_id,
                at=self._clock.now(),
                lease_for=lease_for,
            )
            unit_of_work.commit()
        return renewed

    def succeed(self, lease: JobLease) -> Job:
        now = self._clock.now()
        with self._unit_of_work_factory() as unit_of_work:
            current = self._owned_job(unit_of_work, lease)
            succeeded = current.succeed(at=now)
            operation = self._operation(unit_of_work, current)
            completed: Operation | None = None
            if operation.status is OperationStatus.RUNNING:
                completed = operation.transition_to(OperationStatus.SUCCEEDED, at=now)
            elif operation.status is not OperationStatus.SUCCEEDED:
                raise ConflictError("successful job operation is not running")
            unit_of_work.jobs.release_lease(current.id, worker_id=lease.worker_id)
            unit_of_work.jobs.save(succeeded, expected_updated_at=current.updated_at)
            if completed is not None:
                unit_of_work.operations.save(completed, expected_updated_at=operation.updated_at)
            self._event(unit_of_work, current, "job.succeeded", {"attempt": current.attempt})
            self._settle_billing(
                unit_of_work,
                current.operation_id,
                OperationStatus.SUCCEEDED,
            )
            unit_of_work.commit()
        return succeeded

    def fail(self, lease: JobLease, error: BaseException) -> FailureDisposition:
        now = self._clock.now()
        retryable, error_code = _classify_failure(error)
        with self._unit_of_work_factory() as unit_of_work:
            current = self._owned_job(unit_of_work, lease)
            failed = current.fail(error_code=error_code, at=now)
            operation = self._operation(unit_of_work, current)
            data: dict[str, str | int]
            if retryable and current.attempt < current.max_attempts:
                available_at = now + self._retry_policy.delay_for(current.attempt)
                updated = failed.retry(at=now, available_at=available_at)
                disposition = FailureDisposition.RETRY_SCHEDULED
                event_type = "job.retry_scheduled"
                data = {
                    "attempt": current.attempt,
                    "error_code": error_code,
                    "available_at": available_at.isoformat(),
                }
            else:
                updated = failed
                disposition = FailureDisposition.FAILED
                event_type = "job.failed"
                data = {"attempt": current.attempt, "error_code": error_code}
                if not operation.status.is_terminal:
                    failed_operation = operation.transition_to(OperationStatus.FAILED, at=now)
                    unit_of_work.operations.save(
                        failed_operation,
                        expected_updated_at=operation.updated_at,
                    )
                self._settle_billing(
                    unit_of_work,
                    current.operation_id,
                    OperationStatus.FAILED,
                )
            unit_of_work.jobs.release_lease(current.id, worker_id=lease.worker_id)
            unit_of_work.jobs.save(updated, expected_updated_at=current.updated_at)
            self._event(unit_of_work, current, event_type, data)
            unit_of_work.commit()
        return disposition

    def cancel(self, job_id: JobId) -> Job:
        now = self._clock.now()
        with self._unit_of_work_factory() as unit_of_work:
            current = unit_of_work.jobs.get(job_id)
            if current is None:
                raise NotFoundError(f"job does not exist: {job_id}")
            cancelled = current.cancel(at=now)
            if cancelled is current:
                unit_of_work.commit()
                return current
            operation = self._operation(unit_of_work, current)
            lease = unit_of_work.jobs.get_lease(job_id)
            if lease is not None:
                unit_of_work.jobs.release_lease(job_id, worker_id=lease.worker_id)
            unit_of_work.jobs.save(cancelled, expected_updated_at=current.updated_at)
            if not operation.status.is_terminal:
                cancelled_operation = operation.transition_to(OperationStatus.CANCELLED, at=now)
                unit_of_work.operations.save(
                    cancelled_operation,
                    expected_updated_at=operation.updated_at,
                )
            self._event(unit_of_work, current, "job.cancelled", {"attempt": current.attempt})
            self._settle_billing(
                unit_of_work,
                current.operation_id,
                OperationStatus.CANCELLED,
            )
            unit_of_work.commit()
        return cancelled

    def recover_expired(self, *, limit: int = 100) -> tuple[JobId, ...]:
        now = self._clock.now()
        recovered: list[JobId] = []
        with self._unit_of_work_factory() as unit_of_work:
            leases = unit_of_work.jobs.list_expired_leases(at=now, limit=limit)
            for lease in leases:
                current = lease.job
                failed = current.fail(
                    error_code=ErrorCode.TEMPORARY_UNAVAILABLE.value,
                    at=now,
                )
                if current.attempt < current.max_attempts:
                    available_at = now + self._retry_policy.delay_for(current.attempt)
                    updated = failed.retry(at=now, available_at=available_at)
                    event_type = "job.recovered"
                else:
                    updated = failed
                    event_type = "job.recovery_failed"
                    operation = self._operation(unit_of_work, current)
                    if not operation.status.is_terminal:
                        terminal = operation.transition_to(OperationStatus.FAILED, at=now)
                        unit_of_work.operations.save(
                            terminal,
                            expected_updated_at=operation.updated_at,
                        )
                    self._settle_billing(
                        unit_of_work,
                        current.operation_id,
                        OperationStatus.FAILED,
                    )
                unit_of_work.jobs.release_lease(current.id, worker_id=lease.worker_id)
                unit_of_work.jobs.save(updated, expected_updated_at=current.updated_at)
                self._event(
                    unit_of_work,
                    current,
                    event_type,
                    {"attempt": current.attempt, "worker_id": lease.worker_id},
                )
                recovered.append(current.id)
            unit_of_work.commit()
        return tuple(recovered)

    def _settle_billing(
        self,
        unit_of_work: UnitOfWork,
        operation_id: OperationId,
        status: OperationStatus,
    ) -> None:
        if self._billing_lifecycle is not None:
            self._billing_lifecycle.settle_terminal(
                unit_of_work.billing,
                operation_id,
                status,
            )

    def _prioritize(self, unit_of_work: UnitOfWork, operation: Operation, job: Job) -> Job:
        if self._billing_lifecycle is None:
            return job
        plan_priority = self._billing_lifecycle.queue_priority_in(
            unit_of_work.billing,
            operation.owner_user_id,
        )
        return replace(job, priority=max(job.priority, plan_priority))

    def observe(self) -> Sequence[QueueObservation]:
        now = self._clock.now()
        with self._unit_of_work_factory() as unit_of_work:
            jobs = unit_of_work.jobs.list_unfinished()
        return tuple(
            QueueObservation(
                item.id,
                item.status,
                item.attempt,
                item.max_attempts,
                max(0, int((now - item.created_at).total_seconds() * 1000)),
                item.available_at,
            )
            for item in jobs
        )

    @staticmethod
    def _operation(unit_of_work: UnitOfWork, job: Job) -> Operation:
        operation = unit_of_work.operations.get(job.operation_id)
        if operation is None:
            raise NotFoundError(f"job operation does not exist: {job.operation_id}")
        return operation

    @staticmethod
    def _owned_job(unit_of_work: UnitOfWork, lease: JobLease) -> Job:
        current_lease = unit_of_work.jobs.get_lease(lease.job.id)
        if current_lease is None:
            raise NotFoundError(f"job lease does not exist: {lease.job.id}")
        if current_lease.worker_id != lease.worker_id:
            raise ConflictError("job lease belongs to another worker")
        return current_lease.job

    def _event(
        self,
        unit_of_work: UnitOfWork,
        job: Job,
        event_type: str,
        data: Mapping[str, str | int],
    ) -> None:
        unit_of_work.operation_events.append(
            OperationEvent(
                EventId.new(self._uuid_factory),
                job.operation_id,
                event_type,
                self._clock.now(),
                data,
            )
        )


def _classify_failure(error: BaseException) -> tuple[bool, str]:
    if isinstance(error, DivaError):
        return error.retryable, error.code.value
    return False, ErrorCode.INTERNAL.value
