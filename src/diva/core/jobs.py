"""Persistable job lifecycle independent of any queue implementation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import JobId, OperationId
from diva.core.time import as_utc


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}


@dataclass(frozen=True, slots=True)
class Job:
    """Immutable snapshot of one scheduled capability execution attempt."""

    id: JobId
    operation_id: OperationId
    resource_class: ResourceClass
    queue: str
    status: JobStatus
    attempt: int
    max_attempts: int
    payload: Mapping[str, str]
    available_at: datetime
    created_at: datetime
    updated_at: datetime
    priority: int = 0
    error_code: str | None = None

    def __post_init__(self) -> None:
        queue = self.queue.strip()
        if not queue:
            raise ValidationError("job queue must not be empty")
        if isinstance(self.attempt, bool) or self.attempt < 0:
            raise ValidationError("job attempt must be a non-negative integer")
        if isinstance(self.max_attempts, bool) or self.max_attempts <= 0:
            raise ValidationError("job max_attempts must be a positive integer")
        if self.attempt > self.max_attempts:
            raise ValidationError("job attempt must not exceed max_attempts")
        if (
            not isinstance(self.priority, int)
            or isinstance(self.priority, bool)
            or not 0 <= self.priority <= 100
        ):
            raise ValidationError("job priority must be an integer between 0 and 100")
        if any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, str)
            for key, value in self.payload.items()
        ):
            raise ValidationError("job payload must contain non-empty string keys and values")

        created_at = as_utc(self.created_at)
        updated_at = as_utc(self.updated_at)
        available_at = as_utc(self.available_at)
        if updated_at < created_at:
            raise ValidationError("job updated_at must not precede created_at")
        if self.status is JobStatus.QUEUED and available_at < updated_at:
            raise ValidationError("queued job available_at must not precede updated_at")
        if self.status is JobStatus.FAILED and not self.error_code:
            raise ValidationError("failed job must have an error code")
        if self.status is not JobStatus.FAILED and self.error_code is not None:
            raise ValidationError("only a failed job may have an error code")

        object.__setattr__(self, "queue", queue)
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)
        object.__setattr__(self, "available_at", available_at)

    @classmethod
    def create(
        cls,
        *,
        job_id: JobId,
        operation_id: OperationId,
        resource_class: ResourceClass,
        queue: str,
        max_attempts: int,
        payload: Mapping[str, str],
        now: datetime,
        available_at: datetime | None = None,
        priority: int = 0,
    ) -> Job:
        normalized_now = as_utc(now)
        return cls(
            id=job_id,
            operation_id=operation_id,
            resource_class=resource_class,
            queue=queue,
            status=JobStatus.QUEUED,
            attempt=0,
            max_attempts=max_attempts,
            payload=payload,
            available_at=normalized_now if available_at is None else available_at,
            created_at=normalized_now,
            updated_at=normalized_now,
            priority=priority,
        )

    def start(self, *, at: datetime) -> Job:
        normalized_at = self._transition_time(at)
        if self.status is not JobStatus.QUEUED:
            raise ConflictError(f"cannot start job in {self.status} status")
        if normalized_at < self.available_at:
            raise ConflictError("job is not available yet")
        if self.attempt >= self.max_attempts:
            raise ConflictError("job has exhausted its attempts")
        return replace(  # NOSONAR -- dataclasses.replace preserves the concrete Job type.
            self,
            status=JobStatus.RUNNING,
            attempt=self.attempt + 1,
            updated_at=normalized_at,
        )

    def succeed(self, *, at: datetime) -> Job:
        return self._finish(JobStatus.SUCCEEDED, at=at)

    def fail(self, *, error_code: str, at: datetime) -> Job:
        normalized_error = error_code.strip()
        if not normalized_error:
            raise ValidationError("job failure error code must not be empty")
        return self._finish(JobStatus.FAILED, at=at, error_code=normalized_error)

    def cancel(self, *, at: datetime) -> Job:
        normalized_at = self._transition_time(at)
        if self.status is JobStatus.CANCELLED:
            return self
        if self.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
            raise ConflictError(f"cannot cancel job in {self.status} status")
        return replace(  # NOSONAR -- dataclasses.replace preserves the concrete Job type.
            self,
            status=JobStatus.CANCELLED,
            updated_at=normalized_at,
        )

    def retry(self, *, at: datetime, available_at: datetime) -> Job:
        normalized_at = self._transition_time(at)
        normalized_available = as_utc(available_at)
        if self.status is not JobStatus.FAILED:
            raise ConflictError(f"cannot retry job in {self.status} status")
        if self.attempt >= self.max_attempts:
            raise ConflictError("job has exhausted its attempts")
        if normalized_available < normalized_at:
            raise ValidationError("job retry availability must not precede retry time")
        return replace(  # NOSONAR -- dataclasses.replace preserves the concrete Job type.
            self,
            status=JobStatus.QUEUED,
            available_at=normalized_available,
            updated_at=normalized_at,
            error_code=None,
        )

    def _finish(
        self,
        target: JobStatus,
        *,
        at: datetime,
        error_code: str | None = None,
    ) -> Job:
        normalized_at = self._transition_time(at)
        if self.status is target:
            return self
        if self.status is not JobStatus.RUNNING:
            raise ConflictError(f"cannot finish job in {self.status} status")
        return replace(  # NOSONAR -- dataclasses.replace preserves the concrete Job type.
            self,
            status=target,
            updated_at=normalized_at,
            error_code=error_code,
        )

    def _transition_time(self, at: datetime) -> datetime:
        normalized_at = as_utc(at)
        if normalized_at < self.updated_at:
            raise ValidationError("job transition timestamp must not move backwards")
        return normalized_at


@dataclass(frozen=True, slots=True)
class JobLease:
    """Exclusive, expiring ownership of one running durable job."""

    job: Job
    worker_id: str
    heartbeat_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        worker_id = self.worker_id.strip()
        heartbeat_at = as_utc(self.heartbeat_at)
        expires_at = as_utc(self.expires_at)
        if self.job.status is not JobStatus.RUNNING:
            raise ValidationError("job lease requires a running job")
        if not worker_id:
            raise ValidationError("job lease worker ID must not be empty")
        if expires_at <= heartbeat_at:
            raise ValidationError("job lease expiry must follow its heartbeat")
        object.__setattr__(self, "worker_id", worker_id)
        object.__setattr__(self, "heartbeat_at", heartbeat_at)
        object.__setattr__(self, "expires_at", expires_at)

    @classmethod
    def create(
        cls,
        job: Job,
        *,
        worker_id: str,
        at: datetime,
        lease_for: timedelta,
    ) -> JobLease:
        if lease_for <= timedelta(0):
            raise ValidationError("job lease duration must be positive")
        heartbeat_at = as_utc(at)
        return cls(job, worker_id, heartbeat_at, heartbeat_at + lease_for)

    def heartbeat(self, *, at: datetime, lease_for: timedelta) -> JobLease:
        heartbeat_at = as_utc(at)
        if heartbeat_at < self.heartbeat_at:
            raise ValidationError("job heartbeat timestamp must not move backwards")
        if heartbeat_at >= self.expires_at:
            raise ConflictError("job lease has expired")
        return JobLease.create(
            self.job,
            worker_id=self.worker_id,
            at=heartbeat_at,
            lease_for=lease_for,
        )

    def is_expired(self, *, at: datetime) -> bool:
        return as_utc(at) >= self.expires_at
