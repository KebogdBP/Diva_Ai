from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest

from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.identifiers import JobId, OperationId, UserId
from diva.core.jobs import Job, JobStatus
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
LEASE = timedelta(seconds=30)
LIMITS = {ResourceClass.CPU_MEDIA: 2, ResourceClass.NETWORK: 1}


def setup_database(tmp_path: Path):
    database = tmp_path / "durable.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    return connection_factory(database)


def operation(suffix: int, owner: int = 42) -> Operation:
    return Operation.create(
        operation_id=OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=UserId(owner),
        capability_id="video.convert",
        idempotency_key=f"durable:{suffix}",
        now=NOW,
    )


def job(
    suffix: int,
    parent: Operation,
    *,
    resource: ResourceClass = ResourceClass.CPU_MEDIA,
    available_at: datetime = NOW,
    priority: int = 0,
) -> Job:
    return Job.create(
        job_id=JobId(UUID(f"10000000-0000-4000-8000-{suffix:012d}")),
        operation_id=parent.id,
        resource_class=resource,
        queue="default",
        max_attempts=3,
        payload={"handler": "media"},
        now=NOW,
        available_at=available_at,
        priority=priority,
    )


def add_job(factory, suffix: int, *, owner: int = 42, **kwargs) -> Job:
    parent = operation(suffix, owner)
    item = job(suffix, parent, **kwargs)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(parent)
        unit_of_work.jobs.add(item)
        unit_of_work.commit()
    return item


def claim(factory, worker: str, *, at: datetime = NOW, limits=LIMITS):
    with SQLiteUnitOfWork(factory) as unit_of_work:
        lease = unit_of_work.jobs.claim_next(
            queue="default",
            worker_id=worker,
            at=at,
            lease_for=LEASE,
            per_user_limit=1,
            resource_limits=limits,
        )
        unit_of_work.commit()
    return lease


def test_claim_is_persisted_heartbeated_and_released(tmp_path: Path) -> None:
    factory = setup_database(tmp_path)
    queued = add_job(factory, 1)

    lease = claim(factory, "worker-1")
    assert lease is not None
    assert lease.job.id == queued.id
    assert lease.job.status is JobStatus.RUNNING
    assert lease.job.attempt == 1
    assert claim(factory, "worker-2") is None

    with SQLiteUnitOfWork(factory) as unit_of_work:
        renewed = unit_of_work.jobs.heartbeat(
            queued.id,
            worker_id="worker-1",
            at=NOW + timedelta(seconds=10),
            lease_for=LEASE,
        )
        unit_of_work.commit()
    assert renewed.expires_at == NOW + timedelta(seconds=40)

    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.jobs.release_lease(queued.id, worker_id="worker-1")
        assert not unit_of_work.jobs.release_lease(queued.id, worker_id="worker-1")
        unit_of_work.commit()


def test_claim_enforces_due_time_user_and_resource_limits(tmp_path: Path) -> None:
    factory = setup_database(tmp_path)
    first = add_job(factory, 1, owner=42)
    add_job(factory, 2, owner=42, resource=ResourceClass.NETWORK)
    third = add_job(factory, 3, owner=99)
    add_job(factory, 4, owner=7, available_at=NOW + timedelta(minutes=1))

    first_lease = claim(factory, "worker-1")
    assert first_lease is not None and first_lease.job.id == first.id
    second_lease = claim(factory, "worker-2")
    assert second_lease is not None and second_lease.job.id == third.id
    assert claim(factory, "worker-3") is None


def test_claim_prefers_higher_priority_without_bypassing_availability(tmp_path: Path) -> None:
    factory = setup_database(tmp_path)
    ordinary = add_job(factory, 1, owner=41, priority=0)
    premium = add_job(factory, 2, owner=42, priority=50)
    add_job(
        factory,
        3,
        owner=43,
        priority=100,
        available_at=NOW + timedelta(seconds=1),
    )

    first = claim(factory, "worker-1")
    assert first is not None and first.job.id == premium.id
    second = claim(factory, "worker-2")
    assert second is not None and second.job.id == ordinary.id


def test_claim_is_atomic_across_competing_connections(tmp_path: Path) -> None:
    factory = setup_database(tmp_path)
    queued = add_job(factory, 1)
    barrier = Barrier(2)

    def compete(worker: str):
        barrier.wait()
        return claim(factory, worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, ("worker-1", "worker-2")))

    leases = [item for item in results if item is not None]
    assert len(leases) == 1
    assert leases[0].job.id == queued.id


def test_lease_ownership_expiry_and_query(tmp_path: Path) -> None:
    factory = setup_database(tmp_path)
    queued = add_job(factory, 1)
    assert claim(factory, "worker-1") is not None

    with SQLiteUnitOfWork(factory) as unit_of_work:
        with pytest.raises(ConflictError, match="another worker"):
            unit_of_work.jobs.heartbeat(
                queued.id,
                worker_id="worker-2",
                at=NOW + timedelta(seconds=1),
                lease_for=LEASE,
            )
        with pytest.raises(ConflictError, match="expired"):
            unit_of_work.jobs.heartbeat(
                queued.id,
                worker_id="worker-1",
                at=NOW + LEASE,
                lease_for=LEASE,
            )
        expired = unit_of_work.jobs.list_expired_leases(at=NOW + LEASE, limit=1)
    assert [item.job.id for item in expired] == [queued.id]

    missing = JobId(UUID("10000000-0000-4000-8000-999999999999"))
    with SQLiteUnitOfWork(factory) as unit_of_work, pytest.raises(NotFoundError):
        unit_of_work.jobs.heartbeat(
            missing,
            worker_id="worker",
            at=NOW,
            lease_for=LEASE,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"queue": ""},
        {"worker_id": ""},
        {"lease_for": timedelta(0)},
        {"per_user_limit": 0},
        {"resource_limits": {}},
        {"resource_limits": {ResourceClass.CPU_MEDIA: 0}},
    ],
)
def test_claim_validates_policy(tmp_path: Path, overrides: dict[str, object]) -> None:
    factory = setup_database(tmp_path)
    values = {
        "queue": "default",
        "worker_id": "worker",
        "at": NOW,
        "lease_for": LEASE,
        "per_user_limit": 1,
        "resource_limits": LIMITS,
    }
    values.update(overrides)
    with SQLiteUnitOfWork(factory) as unit_of_work, pytest.raises(ValidationError):
        unit_of_work.jobs.claim_next(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("limit", [0, -1, True])
def test_expired_lease_query_validates_limit(tmp_path: Path, limit: int) -> None:
    factory = setup_database(tmp_path)
    with SQLiteUnitOfWork(factory) as unit_of_work, pytest.raises(ValidationError):
        unit_of_work.jobs.list_expired_leases(at=NOW, limit=limit)
