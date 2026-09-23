"""SQLite implementations of operation lifecycle repositories."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime

from diva.application.ports.repositories import (
    ArtifactRepository,
    JobRepository,
    OperationEventRepository,
    OperationRepository,
    SessionRepository,
)
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.events import EventValue, OperationEvent
from diva.core.identifiers import ArtifactId, ChatId, EventId, JobId, OperationId, UserId
from diva.core.jobs import Job, JobStatus
from diva.core.operations import Operation, OperationStatus
from diva.core.sessions import Session
from diva.core.time import as_utc


def _encode_time(value: datetime) -> str:
    return as_utc(value).isoformat(timespec="microseconds")


def _decode_time(value: str) -> datetime:
    return as_utc(datetime.fromisoformat(value))


def _encode_string_map(value: Mapping[str, str]) -> str:
    return json.dumps(dict(value), sort_keys=True, separators=(",", ":"))


def _decode_string_map(raw: str) -> dict[str, str]:
    decoded: object = json.loads(raw)
    if not isinstance(decoded, dict):
        raise ValueError("metadata must decode to an object")
    result: dict[str, str] = {}
    for key, value in decoded.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("metadata must contain string keys and values")
        result[key] = value
    return result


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

    def list_for_owner(
        self,
        owner_user_id: UserId,
        *,
        limit: int,
        unfinished_only: bool = False,
    ) -> list[Operation]:
        if limit <= 0:
            raise ValidationError("operation list limit must be positive")
        parameters: list[str | int] = [owner_user_id.value]
        unfinished_clause = ""
        if unfinished_only:
            terminal = (
                OperationStatus.SUCCEEDED.value,
                OperationStatus.FAILED.value,
                OperationStatus.CANCELLED.value,
            )
            unfinished_clause = "AND status NOT IN (?, ?, ?)"
            parameters.extend(terminal)
        parameters.append(limit)
        rows = self._connection.execute(
            f"""
            SELECT * FROM operations
            WHERE owner_user_id = ? {unfinished_clause}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,  # noqa: S608 - only a fixed internal clause is interpolated
            parameters,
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


def _session_from_row(row: sqlite3.Row) -> Session:
    return Session(
        owner_user_id=UserId(int(row["owner_user_id"])),
        chat_id=ChatId(int(row["chat_id"])),
        state=str(row["state"]),
        data=_decode_string_map(str(row["data_json"])),
        updated_at=_decode_time(str(row["updated_at"])),
    )


class SQLiteSessionRepository(SessionRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, owner_user_id: UserId, chat_id: ChatId) -> Session | None:
        row = self._connection.execute(
            "SELECT * FROM sessions WHERE owner_user_id = ? AND chat_id = ?",
            (owner_user_id.value, chat_id.value),
        ).fetchone()
        return None if row is None else _session_from_row(row)

    def get_or_add(self, session: Session) -> tuple[Session, bool]:
        existing = self.get(session.owner_user_id, session.chat_id)
        if existing is not None:
            return existing, False
        try:
            self._connection.execute(
                """
                INSERT INTO sessions(owner_user_id, chat_id, state, data_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    session.owner_user_id.value,
                    session.chat_id.value,
                    session.state,
                    _encode_string_map(session.data),
                    _encode_time(session.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            existing = self.get(session.owner_user_id, session.chat_id)
            if existing is not None:
                return existing, False
            raise ConflictError("session could not be created") from error
        return session, True

    def save(self, session: Session, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE sessions SET state = ?, data_json = ?, updated_at = ?
            WHERE owner_user_id = ? AND chat_id = ? AND updated_at = ?
            """,
            (
                session.state,
                _encode_string_map(session.data),
                _encode_time(session.updated_at),
                session.owner_user_id.value,
                session.chat_id.value,
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get(session.owner_user_id, session.chat_id) is None:
            raise NotFoundError("session does not exist")
        raise ConflictError("session was modified concurrently")


def _job_from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=JobId.parse(str(row["id"])),
        operation_id=OperationId.parse(str(row["operation_id"])),
        resource_class=ResourceClass(str(row["resource_class"])),
        queue=str(row["queue"]),
        status=JobStatus(str(row["status"])),
        attempt=int(row["attempt"]),
        max_attempts=int(row["max_attempts"]),
        payload=_decode_string_map(str(row["payload_json"])),
        available_at=_decode_time(str(row["available_at"])),
        created_at=_decode_time(str(row["created_at"])),
        updated_at=_decode_time(str(row["updated_at"])),
        error_code=None if row["error_code"] is None else str(row["error_code"]),
    )


class SQLiteJobRepository(JobRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, job_id: JobId) -> Job | None:
        row = self._connection.execute("SELECT * FROM jobs WHERE id = ?", (str(job_id),)).fetchone()
        return None if row is None else _job_from_row(row)

    def add(self, job: Job) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO jobs(
                    id, operation_id, resource_class, queue, status, attempt, max_attempts,
                    payload_json, available_at, created_at, updated_at, error_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(job.id),
                    str(job.operation_id),
                    job.resource_class.value,
                    job.queue,
                    job.status.value,
                    job.attempt,
                    job.max_attempts,
                    _encode_string_map(job.payload),
                    _encode_time(job.available_at),
                    _encode_time(job.created_at),
                    _encode_time(job.updated_at),
                    job.error_code,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("job could not be created") from error

    def save(self, job: Job, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE jobs
            SET status = ?, attempt = ?, available_at = ?, updated_at = ?, error_code = ?
            WHERE id = ? AND updated_at = ?
            """,
            (
                job.status.value,
                job.attempt,
                _encode_time(job.available_at),
                _encode_time(job.updated_at),
                job.error_code,
                str(job.id),
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get(job.id) is None:
            raise NotFoundError(f"job does not exist: {job.id}")
        raise ConflictError(f"job was modified concurrently: {job.id}")

    def list_unfinished(self) -> list[Job]:
        rows = self._connection.execute(
            """
            SELECT * FROM jobs
            WHERE status IN ('queued', 'running')
            ORDER BY available_at, id
            """
        ).fetchall()
        return [_job_from_row(row) for row in rows]


def _artifact_from_row(row: sqlite3.Row) -> Artifact:
    return Artifact(
        id=ArtifactId.parse(str(row["id"])),
        operation_id=OperationId.parse(str(row["operation_id"])),
        owner_user_id=UserId(int(row["owner_user_id"])),
        kind=ArtifactKind(str(row["kind"])),
        role=ArtifactRole(str(row["role"])),
        storage_key=str(row["storage_key"]),
        filename=str(row["filename"]),
        mime_type=str(row["mime_type"]),
        size_bytes=int(row["size_bytes"]),
        checksum=str(row["checksum"]),
        created_at=_decode_time(str(row["created_at"])),
        expires_at=_decode_time(str(row["expires_at"])),
        metadata=_decode_string_map(str(row["metadata_json"])),
    )


class SQLiteArtifactRepository(ArtifactRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, artifact_id: ArtifactId) -> Artifact | None:
        row = self._connection.execute(
            "SELECT * FROM artifacts WHERE id = ?",
            (str(artifact_id),),
        ).fetchone()
        return None if row is None else _artifact_from_row(row)

    def get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact | None:
        row = self._connection.execute(
            "SELECT * FROM artifacts WHERE id = ? AND owner_user_id = ?",
            (str(artifact_id), owner_user_id.value),
        ).fetchone()
        return None if row is None else _artifact_from_row(row)

    def add(self, artifact: Artifact) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO artifacts(
                    id, operation_id, owner_user_id, kind, role, storage_key, filename,
                    mime_type, size_bytes, checksum, created_at, expires_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(artifact.id),
                    str(artifact.operation_id),
                    artifact.owner_user_id.value,
                    artifact.kind.value,
                    artifact.role.value,
                    artifact.storage_key,
                    artifact.filename,
                    artifact.mime_type,
                    artifact.size_bytes,
                    artifact.checksum,
                    _encode_time(artifact.created_at),
                    _encode_time(artifact.expires_at),
                    _encode_string_map(artifact.metadata),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("artifact could not be created") from error

    def list_for_operation(self, operation_id: OperationId) -> list[Artifact]:
        rows = self._connection.execute(
            """
            SELECT * FROM artifacts WHERE operation_id = ? ORDER BY created_at, id
            """,
            (str(operation_id),),
        ).fetchall()
        return [_artifact_from_row(row) for row in rows]

    def list_expired(self, *, at: datetime, limit: int) -> list[Artifact]:
        if isinstance(limit, bool) or limit <= 0:
            raise ValidationError("artifact expiry query limit must be a positive integer")
        rows = self._connection.execute(
            """
            SELECT * FROM artifacts
            WHERE expires_at <= ?
            ORDER BY expires_at, id
            LIMIT ?
            """,
            (_encode_time(at), limit),
        ).fetchall()
        return [_artifact_from_row(row) for row in rows]

    def delete(self, artifact_id: ArtifactId, owner_user_id: UserId) -> bool:
        cursor = self._connection.execute(
            "DELETE FROM artifacts WHERE id = ? AND owner_user_id = ?",
            (str(artifact_id), owner_user_id.value),
        )
        return cursor.rowcount == 1
