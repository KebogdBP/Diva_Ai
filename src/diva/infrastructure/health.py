"""Secret-safe runtime health and readiness checks."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from diva.infrastructure.config import Settings
from diva.infrastructure.database.connection import open_connection


@dataclass(frozen=True, slots=True)
class HealthCheck:
    name: str
    healthy: bool
    detail: str


@dataclass(frozen=True, slots=True)
class HealthReport:
    status: str
    checks: tuple[HealthCheck, ...]

    @property
    def healthy(self) -> bool:
        return self.status == "ok"

    def as_dict(self) -> dict[str, object]:
        return {"status": self.status, "checks": [asdict(check) for check in self.checks]}


def check_runtime_health(settings: Settings, *, expected_schema_version: int) -> HealthReport:
    """Check local dependencies without contacting Telegram or exposing secrets."""
    checks: list[HealthCheck] = []
    data_dir = settings.data_dir
    checks.append(_disk_check(data_dir, settings.minimum_free_disk_bytes))
    checks.append(_database_check(data_dir / "diva.sqlite3", expected_schema_version))

    required_binaries: set[str] = set()
    if settings.video_enabled or settings.audio_enabled or settings.transcription_enabled:
        required_binaries.update({"ffmpeg", "ffprobe"})
    if settings.video_enabled or settings.audio_enabled:
        required_binaries.update({"deno", "diva-ytdlp"})
        if settings.media_use_aria2c:
            required_binaries.add("aria2c")
    if settings.document_enabled:
        required_binaries.update({"pdftoppm", "soffice"})
    if settings.ocr_enabled:
        required_binaries.update({"pdftoppm", "tesseract"})
    checks.extend(_binary_check(name) for name in sorted(required_binaries))
    return HealthReport(
        status="ok" if all(check.healthy for check in checks) else "unhealthy",
        checks=tuple(checks),
    )


def _disk_check(data_dir: Path, minimum_free_bytes: int) -> HealthCheck:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(data_dir).free
    except OSError as error:
        return HealthCheck("disk", False, f"unavailable: {type(error).__name__}")
    if free < minimum_free_bytes:
        return HealthCheck("disk", False, f"free_bytes={free}; required={minimum_free_bytes}")
    return HealthCheck("disk", True, f"free_bytes={free}")


def _database_check(database_path: Path, expected_schema_version: int) -> HealthCheck:
    if not database_path.is_file():
        return HealthCheck("database", False, "database file is missing")
    try:
        connection = open_connection(database_path)
        try:
            integrity = str(connection.execute("PRAGMA quick_check").fetchone()[0])
            row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            version = int(row[0]) if row is not None and row[0] is not None else 0
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TypeError, ValueError) as error:
        return HealthCheck("database", False, f"unavailable: {type(error).__name__}")
    if integrity != "ok":
        return HealthCheck("database", False, "quick_check failed")
    if version != expected_schema_version:
        return HealthCheck(
            "database",
            False,
            f"schema_version={version}; expected={expected_schema_version}",
        )
    return HealthCheck("database", True, f"schema_version={version}; quick_check=ok")


def _binary_check(name: str) -> HealthCheck:
    venv_binary = Path(sys.executable).parent / name
    available = shutil.which(name) is not None or venv_binary.is_file()
    return HealthCheck(f"binary:{name}", available, "available" if available else "missing")
