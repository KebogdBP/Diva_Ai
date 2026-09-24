"""Verified, online-safe SQLite backup and restore drills."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from diva.infrastructure.database.connection import open_connection


class BackupError(RuntimeError):
    """A backup cannot be created or verified safely."""


@dataclass(frozen=True, slots=True)
class BackupManifest:
    database_file: str
    sha256: str
    size_bytes: int
    schema_version: int
    created_at: str


def create_verified_backup(database_path: Path, destination: Path) -> BackupManifest:
    """Create a consistent SQLite snapshot and verify it by restoring separately."""
    if not database_path.is_file():
        raise BackupError("source database does not exist")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise BackupError("backup destination already exists")
    source = open_connection(database_path)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    except sqlite3.Error as error:
        raise BackupError("SQLite backup failed") from error
    finally:
        target.close()
        source.close()
    destination.chmod(0o600)
    manifest = _inspect_backup(destination)
    manifest_path(destination).write_text(
        json.dumps(asdict(manifest), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest_path(destination).chmod(0o600)
    verify_backup(destination)
    return manifest


def verify_backup(backup_path: Path) -> BackupManifest:
    """Verify manifest, checksum, integrity, and an isolated restore copy."""
    backup_path = _validated_backup_path(backup_path)
    sidecar = manifest_path(backup_path)
    if not sidecar.is_file() or sidecar.is_symlink():
        raise BackupError("backup or manifest does not exist")
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        manifest = BackupManifest(**raw)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise BackupError("backup manifest is invalid") from error
    inspected = _inspect_backup(backup_path, created_at=manifest.created_at)
    if inspected != manifest:
        raise BackupError("backup manifest does not match database")
    with TemporaryDirectory(prefix="diva-restore-drill-") as temp_dir:
        restored = Path(temp_dir) / "restored.sqlite3"
        source = open_connection(backup_path)
        target = open_connection(restored)
        try:
            source.backup(target)
        except sqlite3.Error as error:
            raise BackupError("isolated restore failed") from error
        finally:
            target.close()
            source.close()
        if _inspect_database(restored) != manifest.schema_version:
            raise BackupError("restored database schema does not match manifest")
    return manifest


def manifest_path(backup_path: Path) -> Path:
    return backup_path.with_suffix(backup_path.suffix + ".json")


def _inspect_backup(path: Path, *, created_at: str | None = None) -> BackupManifest:
    try:
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        size_bytes = path.stat().st_size
    except OSError as error:
        raise BackupError("backup cannot be read") from error
    return BackupManifest(
        database_file=path.name,
        sha256=checksum,
        size_bytes=size_bytes,
        schema_version=_inspect_database(path),
        created_at=created_at or datetime.now(UTC).isoformat(timespec="seconds"),
    )


def _validated_backup_path(path: Path) -> Path:
    if path.suffix != ".sqlite3" or path.is_symlink():
        raise BackupError("backup must be a regular .sqlite3 file")
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise BackupError("backup or manifest does not exist") from error
    if not resolved.is_file():
        raise BackupError("backup must be a regular .sqlite3 file")
    return resolved


def _inspect_database(path: Path) -> int:
    try:
        connection = open_connection(path)
        try:
            if str(connection.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
                raise BackupError("backup database integrity check failed")
            row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise BackupError("backup is not a valid Diva_Ai database") from error
    if row is None or row[0] is None:
        raise BackupError("backup has no schema version")
    return int(row[0])
