"""Recovery classification for every operation state."""

from __future__ import annotations

import pytest

from diva.application.recovery import (
    RecoveryDisposition,
    classify_for_recovery,
    classify_job_for_recovery,
)
from diva.core.jobs import JobStatus
from diva.core.operations import OperationStatus


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (OperationStatus.PENDING, RecoveryDisposition.RESCHEDULE),
        (OperationStatus.QUEUED, RecoveryDisposition.RESCHEDULE),
        (OperationStatus.RUNNING, RecoveryDisposition.INTERRUPTED),
        (OperationStatus.DELIVERING, RecoveryDisposition.INTERRUPTED),
        (OperationStatus.SUCCEEDED, RecoveryDisposition.IGNORE_TERMINAL),
        (OperationStatus.FAILED, RecoveryDisposition.IGNORE_TERMINAL),
        (OperationStatus.CANCELLED, RecoveryDisposition.IGNORE_TERMINAL),
    ],
)
def test_every_status_has_recovery_disposition(
    status: OperationStatus,
    expected: RecoveryDisposition,
) -> None:
    assert classify_for_recovery(status) is expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (JobStatus.QUEUED, RecoveryDisposition.RESCHEDULE),
        (JobStatus.RUNNING, RecoveryDisposition.INTERRUPTED),
        (JobStatus.SUCCEEDED, RecoveryDisposition.IGNORE_TERMINAL),
        (JobStatus.FAILED, RecoveryDisposition.IGNORE_TERMINAL),
        (JobStatus.CANCELLED, RecoveryDisposition.IGNORE_TERMINAL),
    ],
)
def test_every_job_status_has_recovery_disposition(
    status: JobStatus,
    expected: RecoveryDisposition,
) -> None:
    assert classify_job_for_recovery(status) is expected
