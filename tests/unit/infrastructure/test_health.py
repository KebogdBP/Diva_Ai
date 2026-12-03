from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from diva.infrastructure.config import load_settings
from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.health import check_runtime_health

MIGRATIONS_DIR = Path(__file__).parents[3] / "migrations" / "versions"


def test_health_reports_ready_database_disk_and_binaries(
    tmp_path: Path,
) -> None:
    settings = load_settings(
        {
            "DIVA_DATA_DIR": str(tmp_path),
            "DIVA_MINIMUM_FREE_DISK_BYTES": "1",
            "DIVA_VIDEO_ENABLED": "false",
            "DIVA_AUDIO_ENABLED": "false",
            "DIVA_DOCUMENT_ENABLED": "false",
        }
    )
    connection = open_connection(tmp_path / "diva.sqlite3")
    migrate(connection, MIGRATIONS_DIR, applied_at=datetime.now(UTC))
    connection.close()

    report = check_runtime_health(settings, expected_schema_version=6)

    assert report.healthy
    assert report.as_dict()["status"] == "ok"
    assert any(check.name == "database" and check.healthy for check in report.checks)


def test_health_fails_for_missing_database_and_binary(tmp_path: Path, monkeypatch: object) -> None:
    settings = load_settings(
        {
            "DIVA_DATA_DIR": str(tmp_path),
            "DIVA_MINIMUM_FREE_DISK_BYTES": "1",
            "DIVA_OCR_ENABLED": "true",
            "OPENAI_API_KEY": "unused",
        }
    )
    from pytest import MonkeyPatch

    assert isinstance(monkeypatch, MonkeyPatch)
    monkeypatch.setattr("diva.infrastructure.health.shutil.which", lambda name: None)

    report = check_runtime_health(settings, expected_schema_version=6)

    assert not report.healthy
    assert any(check.name == "database" and not check.healthy for check in report.checks)
    assert any(check.name == "binary:tesseract" and not check.healthy for check in report.checks)


def test_health_finds_console_script_next_to_runtime(tmp_path: Path, monkeypatch: object) -> None:
    from pytest import MonkeyPatch

    assert isinstance(monkeypatch, MonkeyPatch)
    runtime = tmp_path / "venv" / "bin" / "python"
    runtime.parent.mkdir(parents=True)
    runtime.touch()
    (runtime.parent / "diva-ytdlp").touch()
    monkeypatch.setattr("diva.infrastructure.health.sys.executable", str(runtime))
    monkeypatch.setattr("diva.infrastructure.health.shutil.which", lambda name: None)

    from diva.infrastructure.health import _binary_check

    assert _binary_check("diva-ytdlp").healthy


def test_media_health_requires_deno_runtime(tmp_path: Path, monkeypatch: object) -> None:
    settings = load_settings(
        {
            "DIVA_DATA_DIR": str(tmp_path),
            "DIVA_MINIMUM_FREE_DISK_BYTES": "1",
            "DIVA_DOCUMENT_ENABLED": "false",
        }
    )
    connection = open_connection(tmp_path / "diva.sqlite3")
    migrate(connection, MIGRATIONS_DIR, applied_at=datetime.now(UTC))
    connection.close()

    from pytest import MonkeyPatch

    assert isinstance(monkeypatch, MonkeyPatch)
    monkeypatch.setattr(
        "diva.infrastructure.health.shutil.which",
        lambda name: None if name == "deno" else f"/usr/bin/{name}",
    )

    report = check_runtime_health(settings, expected_schema_version=6)

    assert not report.healthy
    assert any(check.name == "binary:deno" and not check.healthy for check in report.checks)


def test_media_health_requires_aria2c_when_enabled(tmp_path: Path, monkeypatch: object) -> None:
    settings = load_settings(
        {
            "DIVA_DATA_DIR": str(tmp_path),
            "DIVA_MINIMUM_FREE_DISK_BYTES": "1",
            "DIVA_DOCUMENT_ENABLED": "false",
        }
    )
    connection = open_connection(tmp_path / "diva.sqlite3")
    migrate(connection, MIGRATIONS_DIR, applied_at=datetime.now(UTC))
    connection.close()

    from pytest import MonkeyPatch

    assert isinstance(monkeypatch, MonkeyPatch)
    monkeypatch.setattr(
        "diva.infrastructure.health.shutil.which",
        lambda name: None if name == "aria2c" else f"/usr/bin/{name}",
    )

    report = check_runtime_health(settings, expected_schema_version=6)

    assert not report.healthy
    assert any(check.name == "binary:aria2c" and not check.healthy for check in report.checks)
