"""SQLite transaction boundary for operation lifecycle use cases."""

from __future__ import annotations

import sqlite3
from types import TracebackType
from typing import Self

from diva.application.ports.transactions import UnitOfWork
from diva.infrastructure.database.connection import ConnectionFactory
from diva.infrastructure.database.repositories import (
    SQLiteOperationEventRepository,
    SQLiteOperationRepository,
)


class SQLiteUnitOfWork(UnitOfWork):
    """Own exactly one connection and transaction per context entry."""

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory
        self._connection: sqlite3.Connection | None = None
        self._operations: SQLiteOperationRepository | None = None
        self._operation_events: SQLiteOperationEventRepository | None = None
        self._finished = False

    @property
    def operations(self) -> SQLiteOperationRepository:
        if self._operations is None:
            raise RuntimeError("unit of work is not active")
        return self._operations

    @property
    def operation_events(self) -> SQLiteOperationEventRepository:
        if self._operation_events is None:
            raise RuntimeError("unit of work is not active")
        return self._operation_events

    def __enter__(self) -> Self:
        if self._connection is not None:
            raise RuntimeError("unit of work is already active")
        connection = self._connection_factory()
        try:
            connection.execute("BEGIN IMMEDIATE")
        except Exception:
            connection.close()
            raise
        self._connection = connection
        self._operations = SQLiteOperationRepository(connection)
        self._operation_events = SQLiteOperationEventRepository(connection)
        self._finished = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        connection = self._require_connection()
        try:
            if not self._finished:
                connection.rollback()
        finally:
            connection.close()
            self._connection = None
            self._operations = None
            self._operation_events = None
            self._finished = False

    def commit(self) -> None:
        connection = self._require_unfinished_connection()
        connection.commit()
        self._finished = True

    def rollback(self) -> None:
        connection = self._require_unfinished_connection()
        connection.rollback()
        self._finished = True

    def _require_connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RuntimeError("unit of work is not active")
        return self._connection

    def _require_unfinished_connection(self) -> sqlite3.Connection:
        connection = self._require_connection()
        if self._finished:
            raise RuntimeError("unit of work transaction is already finished")
        return connection
