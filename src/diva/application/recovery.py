"""Deterministic recovery classification for operations found after restart."""

from __future__ import annotations

from enum import StrEnum

from diva.core.operations import OperationStatus


class RecoveryDisposition(StrEnum):
    RESCHEDULE = "reschedule"
    INTERRUPTED = "interrupted"
    IGNORE_TERMINAL = "ignore_terminal"


def classify_for_recovery(status: OperationStatus) -> RecoveryDisposition:
    """Classify metadata without claiming that the in-process job survived."""
    if status in {OperationStatus.PENDING, OperationStatus.QUEUED}:
        return RecoveryDisposition.RESCHEDULE
    if status in {OperationStatus.RUNNING, OperationStatus.DELIVERING}:
        return RecoveryDisposition.INTERRUPTED
    return RecoveryDisposition.IGNORE_TERMINAL
