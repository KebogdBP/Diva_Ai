"""Transaction and restart behavior of the SQLite Unit of Work."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.recovery import RecoveryDisposition, classify_for_recovery
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, OperationId, UserId
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    path = tmp_path / "diva.sqlite3"
    connection = open_connection(path)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    return path


def sample_operation() -> Operation:
    return Operation.create(
        operation_id=OperationId(UUID("8c7a8b0e-a7d4-4e1d-a112-65494d5ebca1")),
        owner_user_id=UserId(42),
        capability_id="video.trim",
        idempotency_key="telegram:update:100",
        now=NOW,
    )


def sample_event(operation_id: OperationId) -> OperationEvent:
    return OperationEvent(
        id=EventId(UUID("727c82bf-5f8f-4d00-8a76-666b58b01644")),
        operation_id=operation_id,
        event_type="operation.created",
        occurred_at=NOW,
        data={"source": "telegram", "update_id": 100},
    )


def test_commit_survives_new_connection_and_supports_recovery(database_path: Path) -> None:
    factory = connection_factory(database_path)
    operation = sample_operation()
    event = sample_event(operation.id)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.operation_events.append(event)
        unit_of_work.commit()

    with SQLiteUnitOfWork(factory) as restarted:
        restored = restarted.operations.get(operation.id)
        events = restarted.operation_events.list_for_operation(operation.id)
        unfinished = restarted.operations.list_unfinished()

    assert restored == operation
    assert events == [event]
    assert unfinished == [operation]
    assert classify_for_recovery(restored.status) is RecoveryDisposition.RESCHEDULE


def test_context_without_commit_rolls_back(database_path: Path) -> None:
    factory = connection_factory(database_path)
    operation = sample_operation()
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)

    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.operations.get(operation.id) is None


def test_exception_rolls_back_and_propagates(database_path: Path) -> None:
    factory = connection_factory(database_path)
    operation = sample_operation()

    with (
        pytest.raises(RuntimeError, match="simulated failure"),
        SQLiteUnitOfWork(factory) as unit_of_work,
    ):
        unit_of_work.operations.get_or_add(operation)
        raise RuntimeError("simulated failure")

    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.operations.get(operation.id) is None


def test_explicit_rollback_discards_changes(database_path: Path) -> None:
    factory = connection_factory(database_path)
    operation = sample_operation()
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.rollback()

    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.operations.get(operation.id) is None


def test_unit_of_work_rejects_access_outside_context(database_path: Path) -> None:
    unit_of_work = SQLiteUnitOfWork(connection_factory(database_path))

    with pytest.raises(RuntimeError, match="not active"):
        _ = unit_of_work.operations
    with pytest.raises(RuntimeError, match="not active"):
        _ = unit_of_work.operation_events
    with pytest.raises(RuntimeError, match="not active"):
        unit_of_work.commit()


def test_unit_of_work_cannot_enter_or_finish_twice(database_path: Path) -> None:
    unit_of_work = SQLiteUnitOfWork(connection_factory(database_path))

    with unit_of_work:
        with pytest.raises(RuntimeError, match="already active"):
            unit_of_work.__enter__()
        unit_of_work.commit()
        with pytest.raises(RuntimeError, match="already finished"):
            unit_of_work.commit()
        with pytest.raises(RuntimeError, match="already finished"):
            unit_of_work.rollback()


def test_connection_factory_creates_independent_connections(database_path: Path) -> None:
    factory = connection_factory(database_path)
    first = factory()
    second = factory()

    assert first is not second
    assert first.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    first.close()
    second.close()


def test_failed_transaction_start_does_not_leave_unit_of_work_active() -> None:
    closed_connection = sqlite3.connect(":memory:", isolation_level=None)
    closed_connection.close()
    unit_of_work = SQLiteUnitOfWork(lambda: closed_connection)

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        unit_of_work.__enter__()
    with pytest.raises(RuntimeError, match="not active"):
        _ = unit_of_work.operations
