"""SQLite transaction boundary for operation lifecycle use cases."""

from __future__ import annotations

import sqlite3
from types import TracebackType
from typing import Self

from diva.application.ports.transactions import UnitOfWork
from diva.core.errors import TemporaryUnavailableError
from diva.infrastructure.database.connection import ConnectionFactory
from diva.infrastructure.database.repositories import (
    SQLiteArtifactRepository,
    SQLiteBillingRepository,
    SQLiteDeliveryRepository,
    SQLiteJobRepository,
    SQLiteOperationEventRepository,
    SQLiteOperationRepository,
    SQLiteOperationUsageRepository,
    SQLiteSessionRepository,
    SQLiteTranscriptRepository,
)


class SQLiteUnitOfWork(UnitOfWork):
    """Own exactly one connection and transaction per context entry."""

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory
        self._connection: sqlite3.Connection | None = None
        self._operations: SQLiteOperationRepository | None = None
        self._operation_events: SQLiteOperationEventRepository | None = None
        self._sessions: SQLiteSessionRepository | None = None
        self._jobs: SQLiteJobRepository | None = None
        self._artifacts: SQLiteArtifactRepository | None = None
        self._deliveries: SQLiteDeliveryRepository | None = None
        self._transcripts: SQLiteTranscriptRepository | None = None
        self._billing: SQLiteBillingRepository | None = None
        self._operation_usage: SQLiteOperationUsageRepository | None = None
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

    @property
    def sessions(self) -> SQLiteSessionRepository:
        if self._sessions is None:
            raise RuntimeError("unit of work is not active")
        return self._sessions

    @property
    def jobs(self) -> SQLiteJobRepository:
        if self._jobs is None:
            raise RuntimeError("unit of work is not active")
        return self._jobs

    @property
    def artifacts(self) -> SQLiteArtifactRepository:
        if self._artifacts is None:
            raise RuntimeError("unit of work is not active")
        return self._artifacts

    @property
    def deliveries(self) -> SQLiteDeliveryRepository:
        if self._deliveries is None:
            raise RuntimeError("unit of work is not active")
        return self._deliveries

    @property
    def transcripts(self) -> SQLiteTranscriptRepository:
        if self._transcripts is None:
            raise RuntimeError("unit of work is not active")
        return self._transcripts

    @property
    def billing(self) -> SQLiteBillingRepository:
        if self._billing is None:
            raise RuntimeError("unit of work is not active")
        return self._billing

    @property
    def operation_usage(self) -> SQLiteOperationUsageRepository:
        if self._operation_usage is None:
            raise RuntimeError("unit of work is not active")
        return self._operation_usage

    def __enter__(self) -> Self:
        if self._connection is not None:
            raise RuntimeError("unit of work is already active")
        connection = self._connection_factory()
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            connection.close()
            if error.sqlite_errorcode in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise TemporaryUnavailableError("database is temporarily busy") from error
            raise
        except Exception:
            connection.close()
            raise
        self._connection = connection
        self._operations = SQLiteOperationRepository(connection)
        self._operation_events = SQLiteOperationEventRepository(connection)
        self._sessions = SQLiteSessionRepository(connection)
        self._jobs = SQLiteJobRepository(connection)
        self._artifacts = SQLiteArtifactRepository(connection)
        self._deliveries = SQLiteDeliveryRepository(connection)
        self._transcripts = SQLiteTranscriptRepository(connection)
        self._billing = SQLiteBillingRepository(connection)
        self._operation_usage = SQLiteOperationUsageRepository(connection)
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
            self._sessions = None
            self._jobs = None
            self._artifacts = None
            self._deliveries = None
            self._transcripts = None
            self._billing = None
            self._operation_usage = None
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
