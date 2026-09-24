"""Job lifecycle invariants and transition tests."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job, JobLease, JobStatus

NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


def queued_job(**overrides: object) -> Job:
    values: dict[str, object] = {
        "job_id": JobId(UUID("4817b27d-13f9-44f4-bf0e-8c78348bd41e")),
        "operation_id": OperationId(UUID("8c7a8b0e-a7d4-4e1d-a112-65494d5ebca1")),
        "resource_class": ResourceClass.CPU_MEDIA,
        "queue": "media_cpu",
        "max_attempts": 2,
        "payload": {"preset": "telegram"},
        "now": NOW,
    }
    values.update(overrides)
    return Job.create(**values)  # type: ignore[arg-type]  # boundary validation inputs


def test_create_normalizes_and_freezes_job() -> None:
    payload = {"preset": "telegram"}
    job = queued_job(queue="  media_cpu  ", payload=payload)
    payload["preset"] = "changed"

    assert job.status is JobStatus.QUEUED
    assert job.attempt == 0
    assert job.queue == "media_cpu"
    assert job.payload == {"preset": "telegram"}
    assert job.available_at == NOW
    with pytest.raises(TypeError):
        job.payload["preset"] = "changed"  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        job.queue = "changed"  # type: ignore[misc]


def test_create_accepts_future_availability() -> None:
    available_at = NOW + timedelta(minutes=5)

    assert queued_job(available_at=available_at).available_at == available_at


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"queue": "  "}, "queue"),
        ({"max_attempts": 0}, "positive"),
        ({"max_attempts": True}, "positive"),
        ({"priority": -1}, "priority"),
        ({"priority": 101}, "priority"),
        ({"priority": True}, "priority"),
        ({"payload": {"": "value"}}, "payload"),
        ({"payload": {1: "value"}}, "payload"),
        ({"payload": {"key": 1}}, "payload"),
        ({"available_at": NOW - timedelta(seconds=1)}, "available_at"),
    ],
)
def test_create_rejects_invalid_values(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        queued_job(**overrides)


@pytest.mark.parametrize("attempt", [-1, True])
def test_job_rejects_invalid_attempt(attempt: int) -> None:
    with pytest.raises(ValidationError, match="non-negative"):
        replace(queued_job(), attempt=attempt)


def test_job_rejects_attempt_above_limit() -> None:
    with pytest.raises(ValidationError, match="must not exceed"):
        replace(queued_job(), attempt=3)


def test_job_rejects_updated_before_created() -> None:
    with pytest.raises(ValidationError, match="must not precede created"):
        replace(queued_job(), updated_at=NOW - timedelta(seconds=1))


def test_error_code_matches_failed_status() -> None:
    with pytest.raises(ValidationError, match="failed job must"):
        replace(queued_job(), status=JobStatus.FAILED)
    with pytest.raises(ValidationError, match="only a failed"):
        replace(queued_job(), error_code="unexpected")


def test_success_lifecycle_and_idempotent_completion() -> None:
    queued = queued_job()
    running = queued.start(at=NOW)
    succeeded = running.succeed(at=NOW + timedelta(seconds=1))

    assert running.attempt == 1
    assert succeeded.status is JobStatus.SUCCEEDED
    assert succeeded.succeed(at=NOW + timedelta(days=1)) is succeeded
    assert succeeded.status.is_terminal
    assert not running.status.is_terminal


def test_failure_retry_and_second_attempt() -> None:
    first_running = queued_job().start(at=NOW)
    failed = first_running.fail(error_code="temporary_unavailable", at=NOW + timedelta(seconds=1))
    retry_at = NOW + timedelta(minutes=1)
    queued_again = failed.retry(at=NOW + timedelta(seconds=2), available_at=retry_at)

    assert failed.error_code == "temporary_unavailable"
    assert failed.fail(error_code="ignored", at=NOW + timedelta(days=1)) is failed
    assert queued_again.error_code is None
    assert queued_again.attempt == 1
    with pytest.raises(ConflictError, match="not available"):
        queued_again.start(at=retry_at - timedelta(microseconds=1))
    second_running = queued_again.start(at=retry_at)
    assert second_running.attempt == 2


def test_fail_rejects_empty_error_code() -> None:
    with pytest.raises(ValidationError, match="must not be empty"):
        queued_job().start(at=NOW).fail(error_code="  ", at=NOW)


@pytest.mark.parametrize("method", ["succeed", "fail"])
def test_only_running_job_can_finish(method: str) -> None:
    job = queued_job()

    with pytest.raises(ConflictError, match="cannot finish"):
        if method == "succeed":
            job.succeed(at=NOW)
        else:
            job.fail(error_code="failed", at=NOW)


def test_only_queued_job_can_start() -> None:
    running = queued_job().start(at=NOW)

    with pytest.raises(ConflictError, match="cannot start"):
        running.start(at=NOW)


def test_exhausted_job_cannot_start_or_retry() -> None:
    running = queued_job(max_attempts=1).start(at=NOW)
    failed = running.fail(error_code="temporary", at=NOW)
    exhausted_queued = replace(failed, status=JobStatus.QUEUED, error_code=None)

    with pytest.raises(ConflictError, match="exhausted"):
        exhausted_queued.start(at=NOW)
    with pytest.raises(ConflictError, match="exhausted"):
        failed.retry(at=NOW, available_at=NOW)


def test_cancel_is_allowed_while_queued_or_running_and_idempotent() -> None:
    queued = queued_job()
    queued_cancelled = queued.cancel(at=NOW)
    running_cancelled = queued.start(at=NOW).cancel(at=NOW)

    assert queued_cancelled.status is JobStatus.CANCELLED
    assert running_cancelled.status is JobStatus.CANCELLED
    assert queued_cancelled.cancel(at=NOW + timedelta(days=1)) is queued_cancelled


def test_terminal_job_cannot_be_cancelled() -> None:
    succeeded = queued_job().start(at=NOW).succeed(at=NOW)

    with pytest.raises(ConflictError, match="cannot cancel"):
        succeeded.cancel(at=NOW)


def test_only_failed_job_can_retry() -> None:
    with pytest.raises(ConflictError, match="cannot retry"):
        queued_job().retry(at=NOW, available_at=NOW)


def test_retry_availability_must_follow_retry_time() -> None:
    failed = queued_job().start(at=NOW).fail(error_code="temporary", at=NOW)

    with pytest.raises(ValidationError, match="availability"):
        failed.retry(at=NOW + timedelta(seconds=2), available_at=NOW + timedelta(seconds=1))


def test_transition_time_cannot_move_backwards() -> None:
    with pytest.raises(ValidationError, match="must not move backwards"):
        queued_job().start(at=NOW - timedelta(microseconds=1))


def test_job_lease_lifecycle_and_expiry() -> None:
    running = queued_job().start(at=NOW)
    lease = JobLease.create(
        running,
        worker_id=" worker-1 ",
        at=NOW,
        lease_for=timedelta(seconds=30),
    )
    renewed = lease.heartbeat(
        at=NOW + timedelta(seconds=10),
        lease_for=timedelta(seconds=30),
    )

    assert lease.worker_id == "worker-1"
    assert not lease.is_expired(at=NOW + timedelta(seconds=29))
    assert lease.is_expired(at=NOW + timedelta(seconds=30))
    assert renewed.expires_at == NOW + timedelta(seconds=40)


@pytest.mark.parametrize(
    "build",
    [
        lambda: JobLease.create(
            queued_job(), worker_id="worker", at=NOW, lease_for=timedelta(seconds=1)
        ),
        lambda: JobLease.create(
            queued_job().start(at=NOW),
            worker_id=" ",
            at=NOW,
            lease_for=timedelta(seconds=1),
        ),
        lambda: JobLease.create(
            queued_job().start(at=NOW),
            worker_id="worker",
            at=NOW,
            lease_for=timedelta(0),
        ),
    ],
)
def test_job_lease_rejects_invalid_values(build) -> None:
    with pytest.raises(ValidationError):
        build()


def test_job_lease_rejects_late_or_backwards_heartbeat() -> None:
    lease = JobLease.create(
        queued_job().start(at=NOW),
        worker_id="worker",
        at=NOW,
        lease_for=timedelta(seconds=30),
    )
    with pytest.raises(ValidationError, match="backwards"):
        lease.heartbeat(at=NOW - timedelta(seconds=1), lease_for=timedelta(seconds=30))
    with pytest.raises(ConflictError, match="expired"):
        lease.heartbeat(at=NOW + timedelta(seconds=30), lease_for=timedelta(seconds=30))
    with pytest.raises(ValidationError, match="expiry"):
        replace(lease, expires_at=lease.heartbeat_at)
