"""Small deterministic SQL migration runner with checksum protection."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from diva.core.time import as_utc

_MIGRATION_NAME = re.compile(r"(?P<version>[0-9]{4})_[a-z0-9_]+\.sql")


class MigrationError(RuntimeError):
    """Database schema cannot be migrated safely."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    checksum: str
    sql: str


def _discover(migrations_dir: Path) -> tuple[Migration, ...]:
    if not migrations_dir.is_dir():
        raise MigrationError(f"migration directory does not exist: {migrations_dir}")

    migrations: list[Migration] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        match = _MIGRATION_NAME.fullmatch(path.name)
        if match is None:
            raise MigrationError(f"invalid migration filename: {path.name}")
        sql = path.read_text(encoding="utf-8")
        migrations.append(
            Migration(
                version=int(match.group("version")),
                name=path.name,
                checksum=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                sql=sql,
            )
        )

    versions = [migration.version for migration in migrations]
    if not migrations:
        raise MigrationError("no migrations found")
    if versions != list(range(1, len(migrations) + 1)):
        raise MigrationError("migration versions must be unique and contiguous from 0001")
    return tuple(migrations)


def _statements(sql: str) -> tuple[str, ...]:
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise MigrationError("migration contains an incomplete SQL statement")
    return tuple(statements)


def migrate(connection: sqlite3.Connection, migrations_dir: Path, *, applied_at: datetime) -> int:
    """Apply pending migrations atomically and return the current schema version."""
    migrations = _discover(migrations_dir)
    timestamp = as_utc(applied_at).isoformat(timespec="microseconds")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    applied = {
        int(row[0]): (str(row[1]), str(row[2]))
        for row in connection.execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        )
    }
    known_versions = {migration.version for migration in migrations}
    unknown_versions = set(applied) - known_versions
    if unknown_versions:
        versions = ", ".join(str(version) for version in sorted(unknown_versions))
        raise MigrationError(f"database contains unknown migration versions: {versions}")

    for migration in migrations:
        existing = applied.get(migration.version)
        if existing is not None:
            if existing != (migration.name, migration.checksum):
                raise MigrationError(f"applied migration changed: {migration.name}")
            continue

        try:
            connection.execute("BEGIN IMMEDIATE")
            for statement in _statements(migration.sql):
                connection.execute(statement)
            connection.execute(
                """
                INSERT INTO schema_migrations(version, name, checksum, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (migration.version, migration.name, migration.checksum, timestamp),
            )
            connection.commit()
        except MigrationError:
            connection.rollback()
            raise
        except sqlite3.Error as error:
            connection.rollback()
            raise MigrationError(f"failed to apply migration {migration.name}") from error

    return migrations[-1].version
