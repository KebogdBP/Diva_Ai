from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.ports.files import IncomingContent
from diva.core.errors import ConflictError, TemporaryUnavailableError
from diva.core.identifiers import OperationId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return NOW


class SequenceUuid:
    def __init__(self) -> None:
        self._value = 0

    def __call__(self) -> UUID:
        self._value += 1
        return UUID(f"00000000-0000-4000-8000-{self._value:012d}")


class Source:
    def __init__(self, *, failure: BaseException | None = None) -> None:
        self.failure = failure
        self.opens = 0

    @asynccontextmanager
    async def open(self) -> AsyncIterator[IncomingContent]:
        self.opens += 1

        async def chunks() -> AsyncIterator[bytes]:
            yield b"hello"
            if self.failure is not None:
                raise self.failure

        yield IncomingContent("input.txt", "text/plain", None, chunks())


def setup_workflow(tmp_path: Path) -> tuple[FileIntakeWorkflow, object, IntakePolicy]:
    database_path = tmp_path / "diva.sqlite3"
    connection = open_connection(database_path)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database_path)
    store = FilesystemArtifactStore(tmp_path / "artifacts")
    ids = SequenceUuid()
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        store,
        MagicMimeDetector(),
        FixedClock(),
        ids,
    )
    workflow = FileIntakeWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        FixedClock(),
        ids,
    )
    policy = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"text/plain"}))
    return workflow, factory, policy


def test_successful_intake_is_idempotent_and_persists_terminal_status(tmp_path: Path) -> None:
    workflow, factory, policy = setup_workflow(tmp_path)
    first_source = Source()
    first = asyncio.run(
        workflow.execute(
            first_source,
            owner_user_id=UserId(42),
            idempotency_key="telegram:42:1:file",
            policy=policy,
        )
    )
    duplicate_source = Source(failure=AssertionError("must not open duplicate source"))
    duplicate = asyncio.run(
        workflow.execute(
            duplicate_source,
            owner_user_id=UserId(42),
            idempotency_key="telegram:42:1:file",
            policy=policy,
        )
    )

    assert not first.duplicate
    assert duplicate.duplicate
    assert duplicate.artifact == first.artifact
    assert duplicate_source.opens == 0
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        operation = unit_of_work.operations.get(first.operation_id)
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED


def test_duplicate_unfinished_intake_returns_conflict(tmp_path: Path) -> None:
    workflow, factory, policy = setup_workflow(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        owner_user_id=UserId(42),
        capability_id="file.intake",
        idempotency_key="same",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.commit()

    with pytest.raises(ConflictError, match="already being processed"):
        asyncio.run(
            workflow.execute(
                Source(),
                owner_user_id=UserId(42),
                idempotency_key="same",
                policy=policy,
            )
        )


@pytest.mark.parametrize(
    ("failure", "expected_status"),
    [
        (TemporaryUnavailableError("broken stream"), OperationStatus.FAILED),
        (asyncio.CancelledError(), OperationStatus.CANCELLED),
    ],
)
def test_failure_and_cancellation_set_terminal_status(
    tmp_path: Path,
    failure: BaseException,
    expected_status: OperationStatus,
) -> None:
    workflow, factory, policy = setup_workflow(tmp_path)

    with pytest.raises(type(failure)):
        asyncio.run(
            workflow.execute(
                Source(failure=failure),
                owner_user_id=UserId(42),
                idempotency_key="failure",
                policy=policy,
            )
        )

    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        operations = unit_of_work.operations.list_for_owner(UserId(42), limit=1)
    assert operations[0].status is expected_status


def test_success_transition_failure_discards_artifact_and_marks_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workflow, factory, policy = setup_workflow(tmp_path)
    original = workflow._mark_terminal

    def fail_success(operation: Operation, status: OperationStatus) -> None:
        if status is OperationStatus.SUCCEEDED:
            raise RuntimeError("database transition failed")
        original(operation, status)

    monkeypatch.setattr(workflow, "_mark_terminal", fail_success)
    with pytest.raises(RuntimeError, match="transition"):
        asyncio.run(
            workflow.execute(
                Source(),
                owner_user_id=UserId(42),
                idempotency_key="terminal-failure",
                policy=policy,
            )
        )

    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        operations = unit_of_work.operations.list_for_owner(UserId(42), limit=1)
        artifacts = unit_of_work.artifacts.list_for_operation(operations[0].id)
    assert operations[0].status is OperationStatus.FAILED
    assert artifacts == []

    original(operations[0], OperationStatus.FAILED)
    missing = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        owner_user_id=UserId(42),
        capability_id="file.intake",
        idempotency_key="missing",
        now=NOW,
    )
    running = missing.transition_to(OperationStatus.QUEUED, at=NOW).transition_to(
        OperationStatus.RUNNING,
        at=NOW,
    )
    original(running, OperationStatus.FAILED)
