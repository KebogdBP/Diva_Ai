"""Command-line entry point used for diagnostics and process startup."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from diva import __version__
from diva.infrastructure.config import ConfigurationError, Settings, load_settings
from diva.infrastructure.database.backup import BackupError, create_verified_backup, verify_backup
from diva.infrastructure.database.connection import open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.health import check_runtime_health

if TYPE_CHECKING:
    from diva.interfaces.telegram.app import TelegramApplication

_PACKAGED_MIGRATIONS_DIR = Path(__file__).with_name("migrations")
_SOURCE_MIGRATIONS_DIR = Path(__file__).parents[2] / "migrations" / "versions"
DEFAULT_MIGRATIONS_DIR = (
    _PACKAGED_MIGRATIONS_DIR if _PACKAGED_MIGRATIONS_DIR.is_dir() else _SOURCE_MIGRATIONS_DIR
)


def build_telegram_application(settings: Settings) -> TelegramApplication:
    """Import the large composition root only for Telegram actions."""
    from diva.bootstrap import build_telegram_application as build

    return build(settings)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser without performing I/O."""
    parser = argparse.ArgumentParser(prog="diva", description="Diva_Ai service")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="validate non-secret startup configuration and exit",
    )
    parser.add_argument("--prepare-database", action="store_true", help="apply database migrations")
    parser.add_argument("--health-check", action="store_true", help="run local readiness checks")
    parser.add_argument(
        "--backup", type=Path, metavar="PATH", help="create a verified database backup"
    )
    parser.add_argument(
        "--backup-dir", type=Path, metavar="DIR", help="create a timestamped verified backup"
    )
    parser.add_argument(
        "--verify-backup", type=Path, metavar="PATH", help="run an isolated restore drill"
    )
    parser.add_argument(
        "--require-telegram",
        action="store_true",
        help="require TELEGRAM_BOT_TOKEN while validating configuration",
    )
    parser.add_argument(
        "--run-telegram",
        action="store_true",
        help="start the Telegram long-polling process",
    )
    parser.add_argument(
        "--telegram-smoke",
        action="store_true",
        help="validate Telegram credentials with getMe and exit",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run a safe diagnostic command; service startup is added in Phase 3."""
    parser = build_parser()
    args = parser.parse_args(argv)

    actions = (
        args.check_config,
        args.run_telegram,
        args.prepare_database,
        args.health_check,
        args.backup is not None,
        args.backup_dir is not None,
        args.verify_backup is not None,
        args.telegram_smoke,
    )
    if not any(actions):
        parser.print_help()
        return 0

    if sum(bool(action) for action in actions) != 1:
        parser.error("actions cannot be used together; select exactly one")

    try:
        settings = load_settings(
            require_telegram=args.require_telegram or args.run_telegram or args.telegram_smoke
        )
    except ConfigurationError as error:
        parser.error(str(error))

    if args.run_telegram:
        application = build_telegram_application(settings)
        try:
            asyncio.run(application.run())
        except KeyboardInterrupt:
            return 0
        return 0

    if args.telegram_smoke:
        application = build_telegram_application(settings)

        async def smoke() -> str:
            try:
                identity = await application.bot.get_me()
                return identity.username or str(identity.id)
            finally:
                await application.bot.session.close()

        identity = asyncio.run(smoke())
        print(json.dumps({"status": "ok", "telegram_bot": identity}))
        return 0

    database_path = settings.data_dir / "diva.sqlite3"
    if args.prepare_database:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        connection = open_connection(database_path)
        try:
            version = migrate(connection, DEFAULT_MIGRATIONS_DIR, applied_at=datetime.now(UTC))
        finally:
            connection.close()
        print(json.dumps({"status": "ok", "schema_version": version}))
        return 0

    expected_schema_version = len(tuple(DEFAULT_MIGRATIONS_DIR.glob("*.sql")))
    if args.health_check:
        report = check_runtime_health(settings, expected_schema_version=expected_schema_version)
        print(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True))
        return 0 if report.healthy else 1

    if args.check_config:
        print(
            "Configuration is valid "
            f"(environment={settings.environment}, data_dir={settings.data_dir})"
        )
        return 0

    try:
        if args.backup is not None:
            manifest = create_verified_backup(database_path, args.backup)
        elif args.backup_dir is not None:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            target = args.backup_dir / f"diva-{stamp}-{uuid4().hex[:8]}.sqlite3"
            manifest = create_verified_backup(database_path, target)
        elif args.verify_backup is not None:
            manifest = verify_backup(args.verify_backup)
        else:
            raise AssertionError("unreachable CLI action")
    except BackupError as error:
        parser.error(str(error))
    print(json.dumps({"status": "ok", "backup": manifest.database_file, "sha256": manifest.sha256}))
    return 0
