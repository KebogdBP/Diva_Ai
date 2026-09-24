"""Real SQLite migration tests from an empty database."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import MigrationError, migrate

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
APPLIED_AT = datetime(2026, 9, 23, 18, tzinfo=UTC)


def test_migrate_empty_database_and_repeat_safely(tmp_path: Path) -> None:
    connection = open_connection(tmp_path / "diva.sqlite3")

    assert migrate(connection, MIGRATIONS_DIR, applied_at=APPLIED_AT) == 6
    assert migrate(connection, MIGRATIONS_DIR, applied_at=APPLIED_AT) == 6

    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    migration_rows = connection.execute(
        "SELECT version, name, applied_at FROM schema_migrations ORDER BY version"
    ).fetchall()
    foreign_keys = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
    connection.close()

    assert {
        "schema_migrations",
        "operations",
        "operation_events",
        "sessions",
        "jobs",
        "artifacts",
        "job_leases",
        "delivery_records",
        "transcripts",
        "transcript_segments",
        "billing_accounts",
        "credit_reservations",
        "payment_events",
        "quota_counters",
        "operation_usage",
    } <= tables
    assert [tuple(row) for row in migration_rows] == [
        (1, "0001_operation_lifecycle.sql", APPLIED_AT.isoformat(timespec="microseconds")),
        (2, "0002_execution_metadata.sql", APPLIED_AT.isoformat(timespec="microseconds")),
        (3, "0003_durable_execution.sql", APPLIED_AT.isoformat(timespec="microseconds")),
        (4, "0004_transcripts.sql", APPLIED_AT.isoformat(timespec="microseconds")),
        (5, "0005_billing_and_priority.sql", APPLIED_AT.isoformat(timespec="microseconds")),
        (6, "0006_operation_usage.sql", APPLIED_AT.isoformat(timespec="microseconds")),
    ]
    assert foreign_keys == 1


def test_migrate_detects_changed_applied_file(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    migration = migrations / "0001_initial.sql"
    migration.write_text("CREATE TABLE example (id INTEGER PRIMARY KEY);\n", encoding="utf-8")
    connection = open_connection(tmp_path / "diva.sqlite3")
    migrate(connection, migrations, applied_at=APPLIED_AT)
    migration.write_text("CREATE TABLE changed (id INTEGER PRIMARY KEY);\n", encoding="utf-8")

    with pytest.raises(MigrationError, match="applied migration changed"):
        migrate(connection, migrations, applied_at=APPLIED_AT)
    connection.close()


def test_migrate_existing_phase_five_database_to_durable_schema(tmp_path: Path) -> None:
    old_migrations = tmp_path / "old-migrations"
    old_migrations.mkdir()
    for name in ("0001_operation_lifecycle.sql", "0002_execution_metadata.sql"):
        shutil.copy(MIGRATIONS_DIR / name, old_migrations / name)
    connection = open_connection(tmp_path / "upgrade.sqlite3")
    assert migrate(connection, old_migrations, applied_at=APPLIED_AT) == 2

    assert migrate(connection, MIGRATIONS_DIR, applied_at=APPLIED_AT) == 6
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    connection.close()
    assert {"job_leases", "delivery_records"} <= tables


def test_migrate_rejects_database_newer_than_available_code(tmp_path: Path) -> None:
    connection = open_connection(tmp_path / "diva.sqlite3")
    migrate(connection, MIGRATIONS_DIR, applied_at=APPLIED_AT)
    connection.execute(
        """
        INSERT INTO schema_migrations(version, name, checksum, applied_at)
        VALUES (7, '0007_future.sql', 'future', ?)
        """,
        (APPLIED_AT.isoformat(timespec="microseconds"),),
    )

    with pytest.raises(MigrationError, match="unknown migration versions: 7"):
        migrate(connection, MIGRATIONS_DIR, applied_at=APPLIED_AT)
    connection.close()


@pytest.mark.parametrize("kind", ["missing", "empty"])
def test_migrate_requires_existing_nonempty_directory(tmp_path: Path, kind: str) -> None:
    migrations = tmp_path / "migrations"
    if kind == "empty":
        migrations.mkdir()
    connection = sqlite3.connect(":memory:")

    with pytest.raises(MigrationError, match=r"does not exist|no migrations"):
        migrate(connection, migrations, applied_at=APPLIED_AT)
    connection.close()


def test_migrate_rejects_invalid_filename(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "first.sql").write_text("SELECT 1;\n", encoding="utf-8")

    with (
        closing(sqlite3.connect(":memory:")) as connection,
        pytest.raises(MigrationError, match="invalid migration filename"),
    ):
        migrate(connection, migrations, applied_at=APPLIED_AT)


def test_migrate_requires_contiguous_versions(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0002_second.sql").write_text("SELECT 1;\n", encoding="utf-8")

    with (
        closing(sqlite3.connect(":memory:")) as connection,
        pytest.raises(MigrationError, match="contiguous"),
    ):
        migrate(connection, migrations, applied_at=APPLIED_AT)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("CREATE TABLE unfinished (id INTEGER", "incomplete SQL"),
        ("CREATE TABL broken (id INTEGER);", "failed to apply"),
    ],
)
def test_migrate_rolls_back_invalid_sql(tmp_path: Path, sql: str, expected: str) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_invalid.sql").write_text(sql, encoding="utf-8")
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.row_factory = sqlite3.Row

    with pytest.raises(MigrationError, match=expected):
        migrate(connection, migrations, applied_at=APPLIED_AT)

    assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
    assert not connection.in_transaction
    connection.close()
