"""Repeatable single-host capacity benchmark for infrastructure decisions."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import UUID

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.core.capabilities import ResourceClass
from diva.core.identifiers import JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork


@dataclass(frozen=True, slots=True)
class CapacityThresholds:
    enqueue_p95_ms: float = 50.0
    claim_p95_ms: float = 50.0
    settle_p95_ms: float = 50.0


@dataclass(frozen=True, slots=True)
class LatencySummary:
    mean_ms: float
    p95_ms: float
    maximum_ms: float


@dataclass(frozen=True, slots=True)
class CapacityReport:
    jobs: int
    enqueue: LatencySummary
    claim: LatencySummary
    settle: LatencySummary
    elapsed_ms: float
    throughput_jobs_per_second: float
    passed: bool

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class _Clock:
    def __init__(self) -> None:
        self.value = datetime.now(UTC)

    def now(self) -> datetime:
        return self.value


class _Ids:
    def __init__(self, start: int = 1_000_000) -> None:
        self.value = start

    def __call__(self) -> UUID:
        self.value += 1
        return _uuid4(self.value)


def run_sqlite_capacity_benchmark(
    migrations_dir: Path,
    *,
    jobs: int = 500,
    thresholds: CapacityThresholds = CapacityThresholds(),
) -> CapacityReport:
    """Exercise enqueue/claim/settle transactions against a fresh on-disk database."""
    if isinstance(jobs, bool) or jobs <= 0:
        raise ValueError("jobs must be a positive integer")
    with TemporaryDirectory(prefix="diva-capacity-") as directory:
        database_path = Path(directory) / "diva.sqlite3"
        connection = open_connection(database_path)
        clock = _Clock()
        migrate(connection, migrations_dir, applied_at=clock.now())
        connection.close()
        factory = connection_factory(database_path)
        service = DurableJobService(lambda: SQLiteUnitOfWork(factory), clock, _Ids())
        enqueue_latencies: list[float] = []
        claim_latencies: list[float] = []
        settle_latencies: list[float] = []
        started = perf_counter_ns()
        for index in range(1, jobs + 1):
            operation = Operation.create(
                operation_id=OperationId(_uuid4(index)),
                owner_user_id=UserId((index % 50) + 1),
                capability_id="capacity.noop",
                idempotency_key=f"capacity:{index}",
                now=clock.now(),
            )
            job = Job.create(
                job_id=JobId(_uuid4(jobs + index)),
                operation_id=operation.id,
                resource_class=ResourceClass.CPU_MEDIA,
                queue="capacity",
                max_attempts=1,
                payload={"handler": "noop"},
                now=clock.now(),
            )
            enqueue_latencies.append(_measure(lambda: service.enqueue_operation(operation, job)))
        policy = ClaimPolicy(
            lease_for=timedelta(seconds=30),
            per_user_limit=1,
            resource_limits={ResourceClass.CPU_MEDIA: 1},
        )
        for index in range(jobs):
            claim_started = perf_counter_ns()
            lease = service.claim("capacity", "benchmark-worker", policy)
            claim_latencies.append(_elapsed_ms(claim_started))
            if lease is None:
                raise RuntimeError(f"capacity benchmark exhausted after {index} jobs")
            settle_latencies.append(_measure(lambda lease=lease: service.succeed(lease)))
        elapsed_ms = _elapsed_ms(started)
    enqueue = _summarize(enqueue_latencies)
    claim = _summarize(claim_latencies)
    settle = _summarize(settle_latencies)
    return CapacityReport(
        jobs=jobs,
        enqueue=enqueue,
        claim=claim,
        settle=settle,
        elapsed_ms=elapsed_ms,
        throughput_jobs_per_second=jobs / (elapsed_ms / 1000),
        passed=(
            enqueue.p95_ms <= thresholds.enqueue_p95_ms
            and claim.p95_ms <= thresholds.claim_p95_ms
            and settle.p95_ms <= thresholds.settle_p95_ms
        ),
    )


def _measure(action: object) -> float:
    if not callable(action):
        raise TypeError("benchmark action must be callable")
    started = perf_counter_ns()
    action()
    return _elapsed_ms(started)


def _uuid4(value: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{value:012x}")


def _elapsed_ms(started_ns: int) -> float:
    return (perf_counter_ns() - started_ns) / 1_000_000


def _summarize(values: list[float]) -> LatencySummary:
    ordered = sorted(values)
    p95_index = max(0, math.ceil(len(ordered) * 0.95) - 1)
    return LatencySummary(mean(ordered), ordered[p95_index], ordered[-1])
