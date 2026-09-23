"""Exhaustive and property-based operation state-machine tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.core.errors import InvalidOperationTransitionError, ValidationError
from diva.core.identifiers import OperationId, UserId
from diva.core.operations import Operation, OperationStatus

ALLOWED_DISTINCT_TRANSITIONS = {
    (OperationStatus.PENDING, OperationStatus.QUEUED),
    (OperationStatus.PENDING, OperationStatus.FAILED),
    (OperationStatus.PENDING, OperationStatus.CANCELLED),
    (OperationStatus.QUEUED, OperationStatus.RUNNING),
    (OperationStatus.QUEUED, OperationStatus.FAILED),
    (OperationStatus.QUEUED, OperationStatus.CANCELLED),
    (OperationStatus.RUNNING, OperationStatus.DELIVERING),
    (OperationStatus.RUNNING, OperationStatus.SUCCEEDED),
    (OperationStatus.RUNNING, OperationStatus.FAILED),
    (OperationStatus.RUNNING, OperationStatus.CANCELLED),
    (OperationStatus.DELIVERING, OperationStatus.SUCCEEDED),
    (OperationStatus.DELIVERING, OperationStatus.FAILED),
    (OperationStatus.DELIVERING, OperationStatus.CANCELLED),
}


def at_status(operation: Operation, status: OperationStatus) -> Operation:
    paths = {
        OperationStatus.PENDING: (),
        OperationStatus.QUEUED: (OperationStatus.QUEUED,),
        OperationStatus.RUNNING: (OperationStatus.QUEUED, OperationStatus.RUNNING),
        OperationStatus.DELIVERING: (
            OperationStatus.QUEUED,
            OperationStatus.RUNNING,
            OperationStatus.DELIVERING,
        ),
        OperationStatus.SUCCEEDED: (
            OperationStatus.QUEUED,
            OperationStatus.RUNNING,
            OperationStatus.SUCCEEDED,
        ),
        OperationStatus.FAILED: (OperationStatus.FAILED,),
        OperationStatus.CANCELLED: (OperationStatus.CANCELLED,),
    }
    result = operation
    for index, target in enumerate(paths[status], start=1):
        result = result.transition_to(target, at=operation.created_at + timedelta(seconds=index))
    return result


def test_create_normalizes_values_and_starts_pending(operation: Operation) -> None:
    recreated = Operation.create(
        operation_id=operation.id,
        owner_user_id=operation.owner_user_id,
        capability_id="  video.trim  ",
        idempotency_key="  update:1  ",
        now=datetime(2026, 9, 23, 21, tzinfo=UTC),
    )

    assert recreated.status is OperationStatus.PENDING
    assert recreated.capability_id == "video.trim"
    assert recreated.idempotency_key == "update:1"
    assert recreated.created_at is recreated.updated_at


@pytest.mark.parametrize("field", ["capability_id", "idempotency_key"])
def test_operation_rejects_empty_required_text(operation: Operation, field: str) -> None:
    values = {
        "operation_id": operation.id,
        "owner_user_id": operation.owner_user_id,
        "capability_id": operation.capability_id,
        "idempotency_key": operation.idempotency_key,
        "now": operation.created_at,
    }
    values[field] = "   "

    with pytest.raises(ValidationError, match="must not be empty"):
        Operation.create(**values)  # type: ignore[arg-type]  # parametrized constructor fields


def test_operation_rejects_updated_before_created(operation: Operation) -> None:
    with pytest.raises(ValidationError, match="must not precede"):
        Operation(
            id=operation.id,
            owner_user_id=operation.owner_user_id,
            capability_id=operation.capability_id,
            idempotency_key=operation.idempotency_key,
            status=operation.status,
            created_at=operation.created_at,
            updated_at=operation.created_at - timedelta(seconds=1),
        )


@pytest.mark.parametrize(("source", "target"), sorted(ALLOWED_DISTINCT_TRANSITIONS))
def test_every_allowed_distinct_transition(
    operation: Operation,
    source: OperationStatus,
    target: OperationStatus,
) -> None:
    source_operation = at_status(operation, source)
    transition_time = source_operation.updated_at + timedelta(seconds=1)

    result = source_operation.transition_to(target, at=transition_time)

    assert source_operation.can_transition_to(target)
    assert result.status is target
    assert result.updated_at == transition_time


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (source, target)
        for source in OperationStatus
        for target in OperationStatus
        if source is not target and (source, target) not in ALLOWED_DISTINCT_TRANSITIONS
    ],
)
def test_every_forbidden_distinct_transition(
    operation: Operation,
    source: OperationStatus,
    target: OperationStatus,
) -> None:
    source_operation = at_status(operation, source)

    assert not source_operation.can_transition_to(target)
    with pytest.raises(InvalidOperationTransitionError, match="cannot transition"):
        source_operation.transition_to(target, at=source_operation.updated_at)


@given(st.sampled_from(list(OperationStatus)))
def test_repeating_any_state_is_idempotent(status: OperationStatus) -> None:
    operation = Operation.create(
        operation_id=OperationId(UUID("8c7a8b0e-a7d4-4e1d-a112-65494d5ebca1")),
        owner_user_id=UserId(42),
        capability_id="video.trim",
        idempotency_key="telegram:update:100",
        now=datetime(2026, 9, 23, 18, tzinfo=UTC),
    )
    source_operation = at_status(operation, status)

    result = source_operation.transition_to(
        status,
        at=source_operation.updated_at + timedelta(days=1),
    )

    assert source_operation.can_transition_to(status)
    assert result is source_operation


def test_transition_rejects_time_moving_backwards(operation: Operation) -> None:
    with pytest.raises(ValidationError, match="must not move backwards"):
        operation.transition_to(
            OperationStatus.QUEUED,
            at=operation.updated_at - timedelta(microseconds=1),
        )


def test_status_terminal_classification_is_exhaustive() -> None:
    terminal = {OperationStatus.SUCCEEDED, OperationStatus.FAILED, OperationStatus.CANCELLED}

    assert {status for status in OperationStatus if status.is_terminal} == terminal
