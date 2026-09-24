from __future__ import annotations

from pathlib import Path

import pytest

from diva.infrastructure.capacity import CapacityThresholds, run_sqlite_capacity_benchmark

MIGRATIONS_DIR = Path(__file__).parents[3] / "migrations" / "versions"


def test_capacity_benchmark_completes_every_job(tmp_path: Path) -> None:
    del tmp_path
    report = run_sqlite_capacity_benchmark(
        MIGRATIONS_DIR,
        jobs=20,
        thresholds=CapacityThresholds(5_000, 5_000, 5_000),
    )

    assert report.jobs == 20
    assert report.passed
    assert report.throughput_jobs_per_second > 0
    assert report.enqueue.p95_ms > 0
    assert report.claim.p95_ms > 0
    assert report.settle.p95_ms > 0


def test_capacity_benchmark_enforces_thresholds() -> None:
    report = run_sqlite_capacity_benchmark(
        MIGRATIONS_DIR,
        jobs=1,
        thresholds=CapacityThresholds(0, 0, 0),
    )
    assert not report.passed


@pytest.mark.parametrize("jobs", [0, -1, True])
def test_capacity_benchmark_rejects_invalid_job_count(jobs: int) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        run_sqlite_capacity_benchmark(MIGRATIONS_DIR, jobs=jobs)
