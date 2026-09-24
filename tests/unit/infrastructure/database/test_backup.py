from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from diva.infrastructure.database.backup import BackupError, create_verified_backup, verify_backup
from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import migrate

MIGRATIONS_DIR = Path(__file__).parents[4] / "migrations" / "versions"


def test_backup_round_trip_is_verified_and_private(tmp_path: Path) -> None:
    database = tmp_path / "source.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=datetime.now(UTC))
    connection.close()
    backup = tmp_path / "backup" / "diva.sqlite3"

    created = create_verified_backup(database, backup)
    verified = verify_backup(backup)

    assert verified == created
    assert created.schema_version == 6
    assert created.size_bytes > 0
    assert backup.stat().st_mode & 0o777 == 0o600


def test_backup_rejects_overwrite_and_tampering(tmp_path: Path) -> None:
    database = tmp_path / "source.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=datetime.now(UTC))
    connection.close()
    backup = tmp_path / "backup.sqlite3"
    create_verified_backup(database, backup)

    with pytest.raises(BackupError, match="already exists"):
        create_verified_backup(database, backup)

    backup.write_bytes(backup.read_bytes() + b"tampered")
    with pytest.raises(BackupError, match="does not match"):
        verify_backup(backup)


def test_backup_requires_existing_source(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="does not exist"):
        create_verified_backup(tmp_path / "missing.sqlite3", tmp_path / "backup.sqlite3")


def test_verify_rejects_symlink_and_wrong_extension(tmp_path: Path) -> None:
    target = tmp_path / "target.sqlite3"
    target.write_bytes(b"not-a-database")
    link = tmp_path / "link.sqlite3"
    link.symlink_to(target)

    with pytest.raises(BackupError, match="regular"):
        verify_backup(link)
    with pytest.raises(BackupError, match="regular"):
        verify_backup(tmp_path / "backup.db")
