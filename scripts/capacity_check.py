#!/usr/bin/env python3
"""Run the Phase 13 SQLite load/soak gate and emit machine-readable JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from diva.bootstrap import DEFAULT_MIGRATIONS_DIR
from diva.infrastructure.capacity import run_sqlite_capacity_benchmark


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=500)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run_sqlite_capacity_benchmark(DEFAULT_MIGRATIONS_DIR, jobs=args.jobs)
    rendered = json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
