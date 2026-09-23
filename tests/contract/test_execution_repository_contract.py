"""Shared contracts for session, job and artifact repositories."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.ports.repositories import (
    ArtifactRepository,
    JobRepository,
    OperationRepository,
    SessionRepository,
)
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.identifiers import ArtifactId, ChatId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation
from diva.core.sessions import Session
from diva.core.time import as_utc
from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.repositories import (
    SQLiteArtifactRepository,
    SQLiteJobRepository,
    SQLiteOperationRepository,
    SQLiteSessionRepository,
)

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


class MemorySessionRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[UserId, ChatId], Session] = {}

    def get(self, owner_user_id: UserId, chat_id: ChatId) -> Session | None:
        return self._items.get((owner_user_id, chat_id))

    def get_or_add(self, session: Session) -> tuple[Session, bool]:
        key = (session.owner_user_id, session.chat_id)
        existing = self._items.get(key)
        if existing is not None:
            return existing, False
        self._items[key] = session
        return session, True

    def save(self, session: Session, *, expected_updated_at: datetime) -> None:
        key = (session.owner_user_id, session.chat_id)
        existing = self._items.get(key)
        if existing is None:
            raise NotFoundError("session does not exist")
        if existing.updated_at != as_utc(expected_updated_at):
            raise ConflictError("session was modified concurrently")
        self._items[key] = session


class MemoryJobRepository:
    def __init__(self, operations: dict[OperationId, Operation]) -> None:
        self._operations = operations
        self._items: dict[JobId, Job] = {}

    def get(self, job_id: JobId) -> Job | None:
        return self._items.get(job_id)

    def add(self, job: Job) -> None:
        if job.id in self._items or job.operation_id not in self._operations:
            raise ConflictError("job could not be created")
        self._items[job.id] = job

    def save(self, job: Job, *, expected_updated_at: datetime) -> None:
        existing = self._items.get(job.id)
        if existing is None:
            raise NotFoundError("job does not exist")
        if existing.updated_at != as_utc(expected_updated_at):
            raise ConflictError("job was modified concurrently")
        self._items[job.id] = job

    def list_unfinished(self) -> list[Job]:
        return sorted(
            (job for job in self._items.values() if not job.status.is_terminal),
            key=lambda job: (job.available_at, str(job.id)),
        )


class MemoryArtifactRepository:
    def __init__(self, operations: dict[OperationId, Operation]) -> None:
        self._operations = operations
        self._items: dict[ArtifactId, Artifact] = {}

    def get(self, artifact_id: ArtifactId) -> Artifact | None:
        return self._items.get(artifact_id)

    def get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact | None:
        artifact = self.get(artifact_id)
        if artifact is None or artifact.owner_user_id != owner_user_id:
            return None
        return artifact

    def add(self, artifact: Artifact) -> None:
        storage_keys = {item.storage_key for item in self._items.values()}
        if (
            artifact.id in self._items
            or artifact.operation_id not in self._operations
            or artifact.storage_key in storage_keys
        ):
            raise ConflictError("artifact could not be created")
        self._items[artifact.id] = artifact

    def list_for_operation(self, operation_id: OperationId) -> list[Artifact]:
        return sorted(
            (item for item in self._items.values() if item.operation_id == operation_id),
            key=lambda item: (item.created_at, str(item.id)),
        )

    def list_expired(self, *, at: datetime, limit: int) -> list[Artifact]:
        if isinstance(limit, bool) or limit <= 0:
            raise ValidationError("artifact expiry query limit must be a positive integer")
        return sorted(
            (item for item in self._items.values() if item.is_expired(at=at)),
            key=lambda item: (item.expires_at, str(item.id)),
        )[:limit]

    def delete(self, artifact_id: ArtifactId, owner_user_id: UserId) -> bool:
        artifact = self.get(artifact_id)
        if artifact is None or artifact.owner_user_id != owner_user_id:
            return False
        del self._items[artifact_id]
        return True


@dataclass(slots=True)
class RepositoryBundle:
    operations: OperationRepository
    sessions: SessionRepository
    jobs: JobRepository
    artifacts: ArtifactRepository
    connection: sqlite3.Connection | None = None

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()


@pytest.fixture(params=["memory", "sqlite"])
def repositories(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[RepositoryBundle]:
    if request.param == "memory":
        operation_items: dict[OperationId, Operation] = {}
        operations = _MemoryOperationRepository(operation_items)
        bundle = RepositoryBundle(
            operations=operations,
            sessions=MemorySessionRepository(),
            jobs=MemoryJobRepository(operation_items),
            artifacts=MemoryArtifactRepository(operation_items),
        )
    else:
        connection = open_connection(tmp_path / "execution-contract.sqlite3")
        migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
        bundle = RepositoryBundle(
            operations=SQLiteOperationRepository(connection),
            sessions=SQLiteSessionRepository(connection),
            jobs=SQLiteJobRepository(connection),
            artifacts=SQLiteArtifactRepository(connection),
            connection=connection,
        )
    yield bundle
    bundle.close()


class _MemoryOperationRepository:
    def __init__(self, items: dict[OperationId, Operation]) -> None:
        self._items = items

    def get(self, operation_id: OperationId) -> Operation | None:
        return self._items.get(operation_id)

    def get_by_idempotency_key(self, idempotency_key: str) -> Operation | None:
        return next(
            (item for item in self._items.values() if item.idempotency_key == idempotency_key),
            None,
        )

    def get_or_add(self, operation: Operation) -> tuple[Operation, bool]:
        existing = self.get_by_idempotency_key(operation.idempotency_key)
        if existing is not None:
            return existing, False
        if operation.id in self._items:
            raise ConflictError("operation ID already exists")
        self._items[operation.id] = operation
        return operation, True

    def save(self, operation: Operation, *, expected_updated_at: datetime) -> None:
        raise NotImplementedError

    def list_unfinished(self) -> list[Operation]:
        raise NotImplementedError


def operation(suffix: int = 1) -> Operation:
    return Operation.create(
        operation_id=OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=UserId(42),
        capability_id="video.trim",
        idempotency_key=f"update:{suffix}",
        now=NOW,
    )


def session(*, state: str = "ready", updated_at: datetime = NOW) -> Session:
    return Session(UserId(42), ChatId(-1001), state, {"locale": "ru"}, updated_at)


def job(suffix: int = 1, *, available_at: datetime = NOW) -> Job:
    return Job.create(
        job_id=JobId(UUID(f"20000000-0000-4000-8000-{suffix:012d}")),
        operation_id=operation().id,
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=2,
        payload={"preset": "telegram"},
        now=NOW,
        available_at=available_at,
    )


def artifact(
    suffix: int = 1,
    *,
    created_at: datetime = NOW,
    expires_at: datetime | None = None,
    storage_key: str | None = None,
) -> Artifact:
    return Artifact(
        id=ArtifactId(UUID(f"30000000-0000-4000-8000-{suffix:012d}")),
        operation_id=operation().id,
        owner_user_id=UserId(42),
        kind=ArtifactKind.VIDEO,
        role=ArtifactRole.RESULT,
        storage_key=storage_key or f"operations/one/result-{suffix}.mp4",
        filename=f"result-{suffix}.mp4",
        mime_type="video/mp4",
        size_bytes=1024,
        checksum=f"{suffix:x}" * 64,
        created_at=created_at,
        expires_at=expires_at or created_at + timedelta(hours=1),
        metadata={"codec": "h264"},
    )


def add_parent(repositories: RepositoryBundle) -> Operation:
    parent = operation()
    repositories.operations.get_or_add(parent)
    return parent


def test_session_get_or_add_is_idempotent(repositories: RepositoryBundle) -> None:
    initial = session()
    duplicate = session(state="changed", updated_at=NOW + timedelta(seconds=1))

    assert repositories.sessions.get(UserId(42), ChatId(-1001)) is None
    assert repositories.sessions.get_or_add(initial) == (initial, True)
    assert repositories.sessions.get_or_add(duplicate) == (initial, False)


def test_session_save_uses_optimistic_concurrency(repositories: RepositoryBundle) -> None:
    initial = session()
    repositories.sessions.get_or_add(initial)
    changed = replace(initial, state="awaiting_file", updated_at=NOW + timedelta(seconds=1))
    repositories.sessions.save(changed, expected_updated_at=initial.updated_at)

    assert repositories.sessions.get(initial.owner_user_id, initial.chat_id) == changed
    with pytest.raises(ConflictError, match="modified concurrently"):
        repositories.sessions.save(
            replace(changed, state="stale", updated_at=NOW + timedelta(seconds=2)),
            expected_updated_at=initial.updated_at,
        )


def test_session_save_reports_missing(repositories: RepositoryBundle) -> None:
    missing = session()
    with pytest.raises(NotFoundError, match="does not exist"):
        repositories.sessions.save(missing, expected_updated_at=missing.updated_at)


def test_job_add_get_and_foreign_key(repositories: RepositoryBundle) -> None:
    item = job()
    assert repositories.jobs.get(item.id) is None
    with pytest.raises(ConflictError, match="could not be created"):
        repositories.jobs.add(item)

    add_parent(repositories)
    repositories.jobs.add(item)
    assert repositories.jobs.get(item.id) == item
    with pytest.raises(ConflictError, match="could not be created"):
        repositories.jobs.add(item)


def test_job_save_uses_optimistic_concurrency(repositories: RepositoryBundle) -> None:
    add_parent(repositories)
    queued = job()
    repositories.jobs.add(queued)
    running = queued.start(at=NOW + timedelta(seconds=1))
    repositories.jobs.save(running, expected_updated_at=queued.updated_at)

    assert repositories.jobs.get(queued.id) == running
    with pytest.raises(ConflictError, match="modified concurrently"):
        repositories.jobs.save(
            running.succeed(at=NOW + timedelta(seconds=2)),
            expected_updated_at=queued.updated_at,
        )


def test_job_save_reports_missing(repositories: RepositoryBundle) -> None:
    missing = job()
    with pytest.raises(NotFoundError, match="does not exist"):
        repositories.jobs.save(missing, expected_updated_at=missing.updated_at)


def test_job_list_unfinished_is_ordered(repositories: RepositoryBundle) -> None:
    add_parent(repositories)
    later = job(2, available_at=NOW + timedelta(minutes=1))
    earlier = job(1)
    finished = job(3).start(at=NOW).succeed(at=NOW)
    for item in (later, finished, earlier):
        repositories.jobs.add(item)

    assert list(repositories.jobs.list_unfinished()) == [earlier, later]


def test_artifact_add_get_and_owner_isolation(repositories: RepositoryBundle) -> None:
    item = artifact()
    assert repositories.artifacts.get(item.id) is None
    with pytest.raises(ConflictError, match="could not be created"):
        repositories.artifacts.add(item)

    add_parent(repositories)
    repositories.artifacts.add(item)
    assert repositories.artifacts.get(item.id) == item
    assert repositories.artifacts.get_for_owner(item.id, item.owner_user_id) == item
    assert repositories.artifacts.get_for_owner(item.id, UserId(99)) is None
    with pytest.raises(ConflictError, match="could not be created"):
        repositories.artifacts.add(item)


def test_artifact_storage_key_is_unique(repositories: RepositoryBundle) -> None:
    add_parent(repositories)
    first = artifact(1)
    repositories.artifacts.add(first)

    with pytest.raises(ConflictError, match="could not be created"):
        repositories.artifacts.add(artifact(2, storage_key=first.storage_key))


def test_artifact_delete_enforces_owner_and_is_idempotent(
    repositories: RepositoryBundle,
) -> None:
    add_parent(repositories)
    item = artifact()
    repositories.artifacts.add(item)

    assert not repositories.artifacts.delete(item.id, UserId(99))
    assert repositories.artifacts.get(item.id) == item
    assert repositories.artifacts.delete(item.id, item.owner_user_id)
    assert repositories.artifacts.get(item.id) is None
    assert not repositories.artifacts.delete(item.id, item.owner_user_id)


def test_artifact_lists_by_operation_and_expiry(repositories: RepositoryBundle) -> None:
    parent = add_parent(repositories)
    expired_first = artifact(1, expires_at=NOW + timedelta(minutes=1))
    expired_second = artifact(
        2,
        created_at=NOW + timedelta(seconds=1),
        expires_at=NOW + timedelta(minutes=2),
    )
    active = artifact(
        3,
        created_at=NOW + timedelta(seconds=2),
        expires_at=NOW + timedelta(hours=2),
    )
    for item in (active, expired_second, expired_first):
        repositories.artifacts.add(item)

    assert list(repositories.artifacts.list_for_operation(parent.id)) == [
        expired_first,
        expired_second,
        active,
    ]
    assert list(repositories.artifacts.list_expired(at=NOW + timedelta(minutes=3), limit=1)) == [
        expired_first
    ]


@pytest.mark.parametrize("limit", [0, -1, True])
def test_artifact_expiry_query_requires_positive_limit(
    repositories: RepositoryBundle,
    limit: int,
) -> None:
    with pytest.raises(ValidationError, match="positive integer"):
        repositories.artifacts.list_expired(at=NOW, limit=limit)
