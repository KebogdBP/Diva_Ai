from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.artifact_access import ArtifactAccessService
from diva.application.artifact_cleanup import ArtifactCleanupService, ArtifactCleanupWorker
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import NotFoundError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))
OWNER_ID = UserId(42)


class FixedClock:
    def now(self) -> datetime:
        return NOW


async def chunks(value: bytes) -> object:
    yield value


def setup(tmp_path: Path) -> tuple[object, FilesystemArtifactStore]:
    path = tmp_path / "diva.sqlite3"
    connection = open_connection(path)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(path)
    operation = Operation.create(
        operation_id=OPERATION_ID,
        owner_user_id=OWNER_ID,
        capability_id="file.intake",
        idempotency_key="one",
        now=NOW - timedelta(hours=2),
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.commit()
    return factory, FilesystemArtifactStore(tmp_path / "artifacts")


def create_artifact(
    factory: object,
    store: FilesystemArtifactStore,
    suffix: int,
    *,
    expires_at: datetime,
) -> Artifact:
    async def create() -> Artifact:
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        artifact_id = ArtifactId(UUID(f"30000000-0000-4000-8000-{suffix:012d}"))
        stored = await store.write(
            workspace,
            str(artifact_id),
            chunks(f"content-{suffix}".encode()),  # type: ignore[arg-type]
            max_bytes=100,
        )
        return Artifact(
            artifact_id,
            OPERATION_ID,
            OWNER_ID,
            ArtifactKind.TEXT,
            ArtifactRole.RESULT,
            stored.storage_key,
            f"result-{suffix}.txt",
            "text/plain",
            stored.size_bytes,
            stored.checksum,
            NOW - timedelta(hours=2),
            expires_at,
            {},
        )

    artifact = asyncio.run(create())
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.artifacts.add(artifact)
        unit_of_work.commit()
    return artifact


def test_access_requires_owner_and_active_ttl(tmp_path: Path) -> None:
    factory, store = setup(tmp_path)
    active = create_artifact(factory, store, 1, expires_at=NOW + timedelta(hours=1))
    expired = create_artifact(factory, store, 2, expires_at=NOW)
    access = ArtifactAccessService(lambda: SQLiteUnitOfWork(factory), FixedClock())  # type: ignore[arg-type]

    assert asyncio.run(access.get_for_owner(active.id, OWNER_ID)) == active
    assert asyncio.run(access.get_for_signed_link(active.id)) == active
    with pytest.raises(NotFoundError):
        asyncio.run(access.get_for_owner(active.id, UserId(7)))
    with pytest.raises(NotFoundError):
        asyncio.run(access.get_for_signed_link(expired.id))
    with pytest.raises(NotFoundError):
        asyncio.run(
            access.get_for_signed_link(ArtifactId(UUID("30000000-0000-4000-8000-000000000099")))
        )


def test_cleanup_removes_expired_content_and_metadata_with_limit(tmp_path: Path) -> None:
    factory, store = setup(tmp_path)
    first = create_artifact(factory, store, 1, expires_at=NOW - timedelta(minutes=2))
    second = create_artifact(factory, store, 2, expires_at=NOW - timedelta(minutes=1))
    active = create_artifact(factory, store, 3, expires_at=NOW + timedelta(hours=1))
    cleanup = ArtifactCleanupService(
        lambda: SQLiteUnitOfWork(factory),  # type: ignore[arg-type]
        store,
        FixedClock(),
    )

    report = asyncio.run(cleanup.delete_expired(limit=1))
    assert (report.examined, report.deleted) == (1, 1)
    assert not asyncio.run(store.verify(first))
    assert asyncio.run(store.verify(second))
    assert asyncio.run(store.verify(active))
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        assert unit_of_work.artifacts.get(first.id) is None

    report = asyncio.run(cleanup.delete_expired(limit=10))
    assert (report.examined, report.deleted) == (1, 1)
    assert asyncio.run(cleanup.delete_expired(limit=10)).examined == 0


def test_cleanup_reports_metadata_race_without_counting_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, store = setup(tmp_path)
    create_artifact(factory, store, 1, expires_at=NOW - timedelta(minutes=1))
    cleanup = ArtifactCleanupService(
        lambda: SQLiteUnitOfWork(factory),  # type: ignore[arg-type]
        store,
        FixedClock(),
    )
    monkeypatch.setattr(cleanup, "_delete_metadata", lambda artifact: False)

    report = asyncio.run(cleanup.delete_expired(limit=1))

    assert (report.examined, report.deleted) == (1, 0)


def test_cleanup_worker_validates_configuration_and_propagates_failure() -> None:
    class FailingService:
        async def delete_expired(self, *, limit: int) -> None:
            assert limit == 7
            raise RuntimeError("cleanup failed")

    with pytest.raises(ValueError, match="positive"):
        ArtifactCleanupWorker(FailingService(), interval_seconds=0, batch_size=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="positive"):
        ArtifactCleanupWorker(FailingService(), interval_seconds=1, batch_size=0)  # type: ignore[arg-type]

    worker = ArtifactCleanupWorker(
        FailingService(),  # type: ignore[arg-type]
        interval_seconds=1,
        batch_size=7,
    )
    with pytest.raises(RuntimeError, match="cleanup failed"):
        asyncio.run(worker.run())


def test_cleanup_worker_repeats_until_cancelled() -> None:
    async def scenario() -> int:
        called = asyncio.Event()

        class Service:
            calls = 0

            async def delete_expired(self, *, limit: int) -> None:
                self.calls += 1
                called.set()

        service = Service()
        worker = ArtifactCleanupWorker(
            service,  # type: ignore[arg-type]
            interval_seconds=60,
            batch_size=1,
        )
        task = asyncio.create_task(worker.run())
        await called.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return service.calls

    assert asyncio.run(scenario()) == 1
