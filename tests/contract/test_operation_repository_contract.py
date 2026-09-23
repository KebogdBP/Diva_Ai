"""One behavioral contract shared by the fake and SQLite repositories."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.ports.repositories import OperationEventRepository, OperationRepository
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, OperationId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.core.time import as_utc
from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.repositories import (
    SQLiteOperationEventRepository,
    SQLiteOperationRepository,
)

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


class MemoryOperationRepository:
    def __init__(self, storage: dict[OperationId, Operation]) -> None:
        self._storage = storage

    def get(self, operation_id: OperationId) -> Operation | None:
        return self._storage.get(operation_id)

    def get_by_idempotency_key(self, idempotency_key: str) -> Operation | None:
        return next(
            (item for item in self._storage.values() if item.idempotency_key == idempotency_key),
            None,
        )

    def get_or_add(self, operation: Operation) -> tuple[Operation, bool]:
        existing = self.get_by_idempotency_key(operation.idempotency_key)
        if existing is not None:
            return existing, False
        if operation.id in self._storage:
            raise ConflictError("operation ID already exists")
        self._storage[operation.id] = operation
        return operation, True

    def save(self, operation: Operation, *, expected_updated_at: datetime) -> None:
        existing = self.get(operation.id)
        if existing is None:
            raise NotFoundError("operation does not exist")
        if existing.updated_at != as_utc(expected_updated_at):
            raise ConflictError("operation was modified concurrently")
        self._storage[operation.id] = operation

    def list_unfinished(self) -> list[Operation]:
        return sorted(
            (operation for operation in self._storage.values() if not operation.status.is_terminal),
            key=lambda operation: (operation.created_at, str(operation.id)),
        )

    def list_for_owner(
        self,
        owner_user_id: UserId,
        *,
        limit: int,
        unfinished_only: bool = False,
    ) -> list[Operation]:
        if limit <= 0:
            raise ValidationError("operation list limit must be positive")
        matching = (
            operation
            for operation in self._storage.values()
            if operation.owner_user_id == owner_user_id
            and (not unfinished_only or not operation.status.is_terminal)
        )
        return sorted(
            matching,
            key=lambda operation: (operation.created_at, str(operation.id)),
            reverse=True,
        )[:limit]


class MemoryEventRepository:
    def __init__(
        self,
        operations: dict[OperationId, Operation],
        events: dict[EventId, OperationEvent],
    ) -> None:
        self._operations = operations
        self._events = events

    def append(self, event: OperationEvent) -> None:
        if event.id in self._events or event.operation_id not in self._operations:
            raise ConflictError("operation event could not be appended")
        self._events[event.id] = event

    def list_for_operation(self, operation_id: OperationId) -> list[OperationEvent]:
        return sorted(
            (event for event in self._events.values() if event.operation_id == operation_id),
            key=lambda event: (event.occurred_at, str(event.id)),
        )


@dataclass(slots=True)
class RepositoryBundle:
    operations: OperationRepository
    events: OperationEventRepository
    connection: sqlite3.Connection | None = None

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()


@pytest.fixture(params=["memory", "sqlite"])
def repositories(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[RepositoryBundle]:
    if request.param == "memory":
        operations: dict[OperationId, Operation] = {}
        bundle = RepositoryBundle(
            operations=MemoryOperationRepository(operations),
            events=MemoryEventRepository(operations, {}),
        )
    else:
        connection = open_connection(tmp_path / "contract.sqlite3")
        migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
        bundle = RepositoryBundle(
            operations=SQLiteOperationRepository(connection),
            events=SQLiteOperationEventRepository(connection),
            connection=connection,
        )
    yield bundle
    bundle.close()


def operation(
    suffix: int,
    *,
    idempotency_key: str | None = None,
    status: OperationStatus = OperationStatus.PENDING,
    created_at: datetime = NOW,
) -> Operation:
    operation_id = OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}"))
    pending = Operation.create(
        operation_id=operation_id,
        owner_user_id=UserId(42),
        capability_id="video.trim",
        idempotency_key=idempotency_key or f"update:{suffix}",
        now=created_at,
    )
    if status is OperationStatus.PENDING:
        return pending
    if status in {OperationStatus.FAILED, OperationStatus.CANCELLED}:
        return pending.transition_to(status, at=created_at + timedelta(seconds=1))
    queued = pending.transition_to(OperationStatus.QUEUED, at=created_at + timedelta(seconds=1))
    if status is OperationStatus.QUEUED:
        return queued
    running = queued.transition_to(OperationStatus.RUNNING, at=created_at + timedelta(seconds=2))
    if status is OperationStatus.RUNNING:
        return running
    if status is OperationStatus.DELIVERING:
        return running.transition_to(status, at=created_at + timedelta(seconds=3))
    return running.transition_to(status, at=created_at + timedelta(seconds=3))


def event(suffix: int, operation_id: OperationId, *, offset: int = 0) -> OperationEvent:
    return OperationEvent(
        id=EventId(UUID(f"10000000-0000-4000-8000-{suffix:012d}")),
        operation_id=operation_id,
        event_type="operation.status_changed",
        occurred_at=NOW + timedelta(seconds=offset),
        data={"sequence": suffix, "status": "pending", "cached": False},
    )


def test_get_missing_operation(repositories: RepositoryBundle) -> None:
    assert repositories.operations.get(operation(1).id) is None
    assert repositories.operations.get_by_idempotency_key("missing") is None


def test_list_for_owner_is_newest_first_filtered_and_bounded(
    repositories: RepositoryBundle,
) -> None:
    older = operation(1, created_at=NOW)
    terminal = operation(
        2,
        status=OperationStatus.SUCCEEDED,
        created_at=NOW + timedelta(minutes=1),
    )
    newest = operation(3, created_at=NOW + timedelta(minutes=2))
    other_owner = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000004")),
        owner_user_id=UserId(7),
        capability_id="video.trim",
        idempotency_key="other-owner",
        now=NOW + timedelta(minutes=3),
    )
    for item in (older, terminal, newest, other_owner):
        repositories.operations.get_or_add(item)

    assert repositories.operations.list_for_owner(UserId(42), limit=2) == [newest, terminal]
    assert repositories.operations.list_for_owner(UserId(42), limit=2, unfinished_only=True) == [
        newest,
        older,
    ]
    assert repositories.operations.list_for_owner(UserId(999), limit=1) == []

    with pytest.raises(ValidationError, match="limit"):
        repositories.operations.list_for_owner(UserId(42), limit=0)


def test_get_or_add_is_idempotent_by_external_key(repositories: RepositoryBundle) -> None:
    first = operation(1, idempotency_key="telegram:update:100")
    duplicate_request = operation(2, idempotency_key="telegram:update:100")

    assert repositories.operations.get_or_add(first) == (first, True)
    assert repositories.operations.get_or_add(duplicate_request) == (first, False)
    assert repositories.operations.get(first.id) == first


def test_get_or_add_rejects_duplicate_internal_id(repositories: RepositoryBundle) -> None:
    first = operation(1)
    repositories.operations.get_or_add(first)
    conflicting = Operation.create(
        operation_id=first.id,
        owner_user_id=first.owner_user_id,
        capability_id=first.capability_id,
        idempotency_key="different-key",
        now=first.created_at,
    )

    with pytest.raises(ConflictError, match="operation ID"):
        repositories.operations.get_or_add(conflicting)


def test_save_uses_optimistic_concurrency(repositories: RepositoryBundle) -> None:
    original = operation(1)
    repositories.operations.get_or_add(original)
    queued = original.transition_to(OperationStatus.QUEUED, at=NOW + timedelta(seconds=1))

    repositories.operations.save(queued, expected_updated_at=original.updated_at)

    assert repositories.operations.get(original.id) == queued
    with pytest.raises(ConflictError, match="modified concurrently"):
        repositories.operations.save(
            queued.transition_to(OperationStatus.RUNNING, at=NOW + timedelta(seconds=2)),
            expected_updated_at=original.updated_at,
        )


def test_save_missing_operation(repositories: RepositoryBundle) -> None:
    missing = operation(99)

    with pytest.raises(NotFoundError, match="does not exist"):
        repositories.operations.save(missing, expected_updated_at=missing.updated_at)


def test_list_unfinished_is_ordered_and_excludes_terminal(
    repositories: RepositoryBundle,
) -> None:
    later = operation(2, created_at=NOW + timedelta(minutes=1))
    earlier = operation(1, status=OperationStatus.RUNNING)
    finished = operation(3, status=OperationStatus.SUCCEEDED)
    for item in (later, finished, earlier):
        repositories.operations.get_or_add(item)

    assert list(repositories.operations.list_unfinished()) == [earlier, later]


def test_events_are_append_only_and_ordered(repositories: RepositoryBundle) -> None:
    parent = operation(1)
    repositories.operations.get_or_add(parent)
    later = event(2, parent.id, offset=2)
    earlier = event(1, parent.id, offset=1)
    repositories.events.append(later)
    repositories.events.append(earlier)

    assert list(repositories.events.list_for_operation(parent.id)) == [earlier, later]
    with pytest.raises(ConflictError, match="could not be appended"):
        repositories.events.append(earlier)


def test_event_requires_existing_operation(repositories: RepositoryBundle) -> None:
    orphan = event(1, operation(99).id)

    with pytest.raises(ConflictError, match="could not be appended"):
        repositories.events.append(orphan)
    assert list(repositories.events.list_for_operation(orphan.operation_id)) == []
