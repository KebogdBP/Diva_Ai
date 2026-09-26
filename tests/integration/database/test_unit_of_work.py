"""Transaction and restart behavior of the SQLite Unit of Work."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.recovery import RecoveryDisposition, classify_for_recovery
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import ResourceClass
from diva.core.errors import TemporaryUnavailableError
from diva.core.events import OperationEvent
from diva.core.identifiers import ArtifactId, ChatId, EventId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation
from diva.core.sessions import Session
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


def sample_session() -> Session:
    return Session(UserId(42), ChatId(-1001), "ready", {"locale": "ru"}, NOW)


def sample_job(operation_id: OperationId) -> Job:
    return Job.create(
        job_id=JobId(UUID("4817b27d-13f9-44f4-bf0e-8c78348bd41e")),
        operation_id=operation_id,
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=2,
        payload={"preset": "telegram"},
        now=NOW,
    )


def sample_artifact(operation_id: OperationId) -> Artifact:
    return Artifact(
        id=ArtifactId(UUID("69f6886d-d966-48ae-b3a8-0a80ea592389")),
        operation_id=operation_id,
        owner_user_id=UserId(42),
        kind=ArtifactKind.VIDEO,
        role=ArtifactRole.RESULT,
        storage_key="operations/one/result.mp4",
        filename="result.mp4",
        mime_type="video/mp4",
        size_bytes=1024,
        checksum="a" * 64,
        created_at=NOW,
        expires_at=NOW + timedelta(hours=1),
        metadata={"codec": "h264"},
    )


def test_commit_survives_new_connection_and_supports_recovery(database_path: Path) -> None:
    factory = connection_factory(database_path)
    operation = sample_operation()
    event = sample_event(operation.id)
    session = sample_session()
    job = sample_job(operation.id)
    artifact = sample_artifact(operation.id)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.sessions is not None
        assert unit_of_work.jobs is not None
        assert unit_of_work.artifacts is not None
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.operation_events.append(event)
        unit_of_work.sessions.get_or_add(session)
        unit_of_work.jobs.add(job)
        unit_of_work.artifacts.add(artifact)
        unit_of_work.commit()

    with SQLiteUnitOfWork(factory) as restarted:
        restored = restarted.operations.get(operation.id)
        events = restarted.operation_events.list_for_operation(operation.id)
        unfinished = restarted.operations.list_unfinished()
        restored_session = restarted.sessions.get(session.owner_user_id, session.chat_id)
        restored_job = restarted.jobs.get(job.id)
        restored_artifact = restarted.artifacts.get_for_owner(
            artifact.id,
            artifact.owner_user_id,
        )

    assert restored == operation
    assert events == [event]
    assert unfinished == [operation]
    assert restored_session == session
    assert restored_job == job
    assert restored_artifact == artifact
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
        _ = unit_of_work.sessions
    with pytest.raises(RuntimeError, match="not active"):
        _ = unit_of_work.jobs
    with pytest.raises(RuntimeError, match="not active"):
        _ = unit_of_work.artifacts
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


def test_locked_transaction_start_is_reported_as_transient(database_path: Path) -> None:
    blocker = sqlite3.connect(database_path, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        locked_connection = sqlite3.connect(database_path, isolation_level=None, timeout=0)
        unit_of_work = SQLiteUnitOfWork(lambda: locked_connection)
        with pytest.raises(TemporaryUnavailableError, match="temporarily busy"):
            unit_of_work.__enter__()
        with pytest.raises(RuntimeError, match="not active"):
            _ = unit_of_work.operations
    finally:
        blocker.rollback()
        blocker.close()
