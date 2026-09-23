"""Explicit SQLite connection creation with production-safe defaults."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

type ConnectionFactory = Callable[[], sqlite3.Connection]


def open_connection(database_path: Path) -> sqlite3.Connection:
    """Open one connection without creating parent directories implicitly."""
    connection = sqlite3.connect(database_path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def connection_factory(database_path: Path) -> ConnectionFactory:
    """Create a reusable factory suitable for a Unit of Work."""

    def create() -> sqlite3.Connection:
        return open_connection(database_path)

    return create
