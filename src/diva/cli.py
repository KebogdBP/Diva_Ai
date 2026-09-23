"""Command-line entry point used for diagnostics and process startup."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from diva import __version__
from diva.bootstrap import build_telegram_application
from diva.infrastructure.config import ConfigurationError, load_settings


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser without performing I/O."""
    parser = argparse.ArgumentParser(prog="diva", description="Diva_Ai service")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="validate non-secret startup configuration and exit",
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run a safe diagnostic command; service startup is added in Phase 3."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.check_config and not args.run_telegram:
        parser.print_help()
        return 0

    if args.check_config and args.run_telegram:
        parser.error("--check-config and --run-telegram cannot be used together")

    try:
        settings = load_settings(require_telegram=args.require_telegram or args.run_telegram)
    except ConfigurationError as error:
        parser.error(str(error))

    if args.run_telegram:
        application = build_telegram_application(settings)
        try:
            asyncio.run(application.run())
        except KeyboardInterrupt:
            return 0
        return 0

    print(
        f"Configuration is valid (environment={settings.environment}, data_dir={settings.data_dir})"
    )
    return 0
