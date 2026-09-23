"""SQLite implementations of operation lifecycle repositories."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from diva.application.ports.repositories import OperationEventRepository, OperationRepository
from diva.core.errors import ConflictError, NotFoundError
from diva.core.events import EventValue, OperationEvent
from diva.core.identifiers import EventId, OperationId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.core.time import as_utc


def _encode_time(value: datetime) -> str:
    return as_utc(value).isoformat(timespec="microseconds")


def _decode_time(value: str) -> datetime:
    return as_utc(datetime.fromisoformat(value))


def _operation_from_row(row: sqlite3.Row) -> Operation:
    return Operation(
        id=OperationId.parse(str(row["id"])),
        owner_user_id=UserId(int(row["owner_user_id"])),
        capability_id=str(row["capability_id"]),
        idempotency_key=str(row["idempotency_key"]),
        status=OperationStatus(str(row["status"])),
        created_at=_decode_time(str(row["created_at"])),
        updated_at=_decode_time(str(row["updated_at"])),
    )


def _decode_event_data(raw: str) -> dict[str, EventValue]:
    decoded: object = json.loads(raw)
    if not isinstance(decoded, dict):
        raise ValueError("event data must decode to an object")

    result: dict[str, EventValue] = {}
    for key, value in decoded.items():
        if not isinstance(key, str):
            raise ValueError("event data key must be a string")
        if not isinstance(value, (str, int, float, bool)) and value is not None:
            raise ValueError("event data value must be a JSON scalar")
        result[key] = value
    return result


def _event_from_row(row: sqlite3.Row) -> OperationEvent:
    return OperationEvent(
        id=EventId.parse(str(row["id"])),
        operation_id=OperationId.parse(str(row["operation_id"])),
        event_type=str(row["event_type"]),
        occurred_at=_decode_time(str(row["occurred_at"])),
        data=_decode_event_data(str(row["data_json"])),
    )


class SQLiteOperationRepository(OperationRepository):
    """Operation snapshots stored in a caller-owned SQLite transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, operation_id: OperationId) -> Operation | None:
        row = self._connection.execute(
            "SELECT * FROM operations WHERE id = ?",
            (str(operation_id),),
        ).fetchone()
        return None if row is None else _operation_from_row(row)

    def get_by_idempotency_key(self, idempotency_key: str) -> Operation | None:
        row = self._connection.execute(
            "SELECT * FROM operations WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return None if row is None else _operation_from_row(row)

    def get_or_add(self, operation: Operation) -> tuple[Operation, bool]:
        existing = self.get_by_idempotency_key(operation.idempotency_key)
        if existing is not None:
            return existing, False
        try:
            self._connection.execute(
                """
                INSERT INTO operations(
                    id, owner_user_id, capability_id, idempotency_key,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(operation.id),
                    operation.owner_user_id.value,
                    operation.capability_id,
                    operation.idempotency_key,
                    operation.status.value,
                    _encode_time(operation.created_at),
                    _encode_time(operation.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            existing = self.get_by_idempotency_key(operation.idempotency_key)
            if existing is not None:
                return existing, False
            raise ConflictError("operation ID already exists") from error
        return operation, True

    def save(self, operation: Operation, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE operations
            SET status = ?, updated_at = ?
            WHERE id = ? AND updated_at = ?
            """,
            (
                operation.status.value,
                _encode_time(operation.updated_at),
                str(operation.id),
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get(operation.id) is None:
            raise NotFoundError(f"operation does not exist: {operation.id}")
        raise ConflictError(f"operation was modified concurrently: {operation.id}")

    def list_unfinished(self) -> list[Operation]:
        terminal = (
            OperationStatus.SUCCEEDED.value,
            OperationStatus.FAILED.value,
            OperationStatus.CANCELLED.value,
        )
        rows = self._connection.execute(
            """
            SELECT * FROM operations
            WHERE status NOT IN (?, ?, ?)
            ORDER BY created_at, id
            """,
            terminal,
        ).fetchall()
        return [_operation_from_row(row) for row in rows]


class SQLiteOperationEventRepository(OperationEventRepository):
    """Append-only structured event storage."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def append(self, event: OperationEvent) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO operation_events(id, operation_id, event_type, occurred_at, data_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(event.id),
                    str(event.operation_id),
                    event.event_type,
                    _encode_time(event.occurred_at),
                    json.dumps(
                        dict(event.data),
                        sort_keys=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    ),
                ),
            )
        except (sqlite3.IntegrityError, ValueError) as error:
            raise ConflictError("operation event could not be appended") from error

    def list_for_operation(self, operation_id: OperationId) -> list[OperationEvent]:
        rows = self._connection.execute(
            """
            SELECT * FROM operation_events
            WHERE operation_id = ?
            ORDER BY occurred_at, id
            """,
            (str(operation_id),),
        ).fetchall()
        return [_event_from_row(row) for row in rows]
