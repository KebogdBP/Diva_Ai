"""SQLite implementations of operation lifecycle repositories."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta

from diva.application.ports.repositories import (
    ArtifactRepository,
    BillingRepository,
    DeliveryRepository,
    JobRepository,
    OperationEventRepository,
    OperationRepository,
    OperationUsageRepository,
    SessionRepository,
    TranscriptRepository,
)
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.billing import (
    BillingAccount,
    CreditReservation,
    PaymentEvent,
    QuotaCounter,
    ReservationStatus,
)
from diva.core.capabilities import ResourceClass
from diva.core.delivery import DeliveryRecord, DeliveryStatus
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.events import EventValue, OperationEvent
from diva.core.identifiers import (
    ArtifactId,
    ChatId,
    CreditReservationId,
    EventId,
    JobId,
    OperationId,
    SegmentId,
    TranscriptId,
    UserId,
)
from diva.core.jobs import Job, JobLease, JobStatus
from diva.core.operations import Operation, OperationStatus
from diva.core.sessions import Session
from diva.core.time import as_utc
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.core.usage import OperationUsage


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
        if unfinished_only:
            terminal = (
                OperationStatus.SUCCEEDED.value,
                OperationStatus.FAILED.value,
                OperationStatus.CANCELLED.value,
            )
            rows = self._connection.execute(
                """
                SELECT * FROM operations
                WHERE owner_user_id = ? AND status NOT IN (?, ?, ?)
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (owner_user_id.value, *terminal, limit),
            ).fetchall()
        else:
            rows = self._connection.execute(
                """
                SELECT * FROM operations
                WHERE owner_user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (owner_user_id.value, limit),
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
        priority=int(row["priority"]),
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
                    payload_json, available_at, created_at, updated_at, priority, error_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    job.priority,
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

    def list_for_operation(self, operation_id: OperationId) -> list[Job]:
        rows = self._connection.execute(
            """
            SELECT * FROM jobs
            WHERE operation_id = ?
            ORDER BY created_at, id
            """,
            (str(operation_id),),
        ).fetchall()
        return [_job_from_row(row) for row in rows]

    def claim_next(
        self,
        *,
        queue: str,
        worker_id: str,
        at: datetime,
        lease_for: timedelta,
        per_user_limit: int,
        resource_limits: Mapping[ResourceClass, int],
    ) -> JobLease | None:
        normalized_queue = queue.strip()
        normalized_worker = worker_id.strip()
        if not normalized_queue or not normalized_worker:
            raise ValidationError("job claim queue and worker ID must not be empty")
        if isinstance(per_user_limit, bool) or per_user_limit <= 0:
            raise ValidationError("per-user job limit must be a positive integer")
        if not resource_limits or any(
            isinstance(limit, bool) or limit <= 0 for limit in resource_limits.values()
        ):
            raise ValidationError("resource job limits must be positive integers")
        if lease_for <= timedelta(0):
            raise ValidationError("job lease duration must be positive")
        encoded_at = _encode_time(at)
        rows = self._connection.execute(
            """
            SELECT jobs.*, operations.owner_user_id
            FROM jobs
            JOIN operations ON operations.id = jobs.operation_id
            WHERE jobs.queue = ? AND jobs.status = 'queued' AND jobs.available_at <= ?
            ORDER BY jobs.priority DESC, jobs.available_at, jobs.id
            """,
            (normalized_queue, encoded_at),
        ).fetchall()
        for row in rows:
            job = _job_from_row(row)
            resource_limit = resource_limits.get(job.resource_class)
            if resource_limit is None:
                continue
            active_resource = int(
                self._connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM job_leases
                    JOIN jobs ON jobs.id = job_leases.job_id
                    WHERE jobs.resource_class = ? AND job_leases.expires_at > ?
                    """,
                    (job.resource_class.value, encoded_at),
                ).fetchone()[0]
            )
            if active_resource >= resource_limit:
                continue
            active_user = int(
                self._connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM job_leases
                    JOIN jobs ON jobs.id = job_leases.job_id
                    JOIN operations ON operations.id = jobs.operation_id
                    WHERE operations.owner_user_id = ? AND job_leases.expires_at > ?
                    """,
                    (int(row["owner_user_id"]), encoded_at),
                ).fetchone()[0]
            )
            if active_user >= per_user_limit:
                continue
            running = job.start(at=at)
            self.save(running, expected_updated_at=job.updated_at)
            lease = JobLease.create(
                running,
                worker_id=normalized_worker,
                at=at,
                lease_for=lease_for,
            )
            self._connection.execute(
                """
                INSERT INTO job_leases(job_id, worker_id, heartbeat_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    str(running.id),
                    lease.worker_id,
                    _encode_time(lease.heartbeat_at),
                    _encode_time(lease.expires_at),
                ),
            )
            return lease
        return None

    def get_lease(self, job_id: JobId) -> JobLease | None:
        row = self._connection.execute(
            "SELECT worker_id, heartbeat_at, expires_at FROM job_leases WHERE job_id = ?",
            (str(job_id),),
        ).fetchone()
        if row is None:
            return None
        job = self.get(job_id)
        if job is None:
            raise NotFoundError(f"leased job does not exist: {job_id}")
        return JobLease(
            job,
            str(row["worker_id"]),
            _decode_time(str(row["heartbeat_at"])),
            _decode_time(str(row["expires_at"])),
        )

    def heartbeat(
        self,
        job_id: JobId,
        *,
        worker_id: str,
        at: datetime,
        lease_for: timedelta,
    ) -> JobLease:
        current = self.get_lease(job_id)
        if current is None:
            raise NotFoundError(f"job lease does not exist: {job_id}")
        if current.worker_id != worker_id.strip():
            raise ConflictError("job lease belongs to another worker")
        updated = current.heartbeat(at=at, lease_for=lease_for)
        cursor = self._connection.execute(
            """
            UPDATE job_leases SET heartbeat_at = ?, expires_at = ?
            WHERE job_id = ? AND worker_id = ? AND heartbeat_at = ?
            """,
            (
                _encode_time(updated.heartbeat_at),
                _encode_time(updated.expires_at),
                str(job_id),
                current.worker_id,
                _encode_time(current.heartbeat_at),
            ),
        )
        if cursor.rowcount != 1:
            raise ConflictError("job lease was modified concurrently")
        return updated

    def release_lease(self, job_id: JobId, *, worker_id: str) -> bool:
        current = self.get_lease(job_id)
        if current is None:
            return False
        if current.worker_id != worker_id.strip():
            raise ConflictError("job lease belongs to another worker")
        cursor = self._connection.execute(
            "DELETE FROM job_leases WHERE job_id = ? AND worker_id = ?",
            (str(job_id), current.worker_id),
        )
        return cursor.rowcount == 1

    def list_expired_leases(self, *, at: datetime, limit: int) -> list[JobLease]:
        if isinstance(limit, bool) or limit <= 0:
            raise ValidationError("job lease query limit must be a positive integer")
        rows = self._connection.execute(
            """
            SELECT job_id FROM job_leases
            WHERE expires_at <= ?
            ORDER BY expires_at, job_id
            LIMIT ?
            """,
            (_encode_time(at), limit),
        ).fetchall()
        leases: list[JobLease] = []
        for row in rows:
            lease = self.get_lease(JobId.parse(str(row["job_id"])))
            if lease is not None:
                leases.append(lease)
        return leases


def _delivery_from_row(row: sqlite3.Row) -> DeliveryRecord:
    return DeliveryRecord(
        idempotency_key=str(row["idempotency_key"]),
        operation_id=OperationId.parse(str(row["operation_id"])),
        target=str(row["target"]),
        status=DeliveryStatus(str(row["status"])),
        external_id=None if row["external_id"] is None else str(row["external_id"]),
        created_at=_decode_time(str(row["created_at"])),
        updated_at=_decode_time(str(row["updated_at"])),
    )


class SQLiteDeliveryRepository(DeliveryRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, idempotency_key: str) -> DeliveryRecord | None:
        row = self._connection.execute(
            "SELECT * FROM delivery_records WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return None if row is None else _delivery_from_row(row)

    def get_or_add(self, record: DeliveryRecord) -> tuple[DeliveryRecord, bool]:
        existing = self.get(record.idempotency_key)
        if existing is not None:
            return existing, False
        try:
            self._connection.execute(
                """
                INSERT INTO delivery_records(
                    idempotency_key, operation_id, target, status, external_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.idempotency_key,
                    str(record.operation_id),
                    record.target,
                    record.status.value,
                    record.external_id,
                    _encode_time(record.created_at),
                    _encode_time(record.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            existing = self.get(record.idempotency_key)
            if existing is not None:
                return existing, False
            raise ConflictError("delivery record could not be created") from error
        return record, True

    def save(self, record: DeliveryRecord, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE delivery_records
            SET status = ?, external_id = ?, updated_at = ?
            WHERE idempotency_key = ? AND updated_at = ?
            """,
            (
                record.status.value,
                record.external_id,
                _encode_time(record.updated_at),
                record.idempotency_key,
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get(record.idempotency_key) is None:
            raise NotFoundError("delivery record does not exist")
        raise ConflictError("delivery record was modified concurrently")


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


class SQLiteTranscriptRepository(TranscriptRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, transcript_id: TranscriptId) -> Transcript | None:
        row = self._connection.execute(
            "SELECT * FROM transcripts WHERE id = ?",
            (str(transcript_id),),
        ).fetchone()
        return None if row is None else self._from_row(row)

    def get_by_cache_key(self, cache_key: str) -> Transcript | None:
        row = self._connection.execute(
            "SELECT * FROM transcripts WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        return None if row is None else self._from_row(row)

    def get_for_operation(self, operation_id: OperationId) -> Transcript | None:
        rows = self._connection.execute(
            "SELECT * FROM transcripts WHERE operation_id = ? ORDER BY created_at, id LIMIT 2",
            (str(operation_id),),
        ).fetchall()
        if len(rows) > 1:
            raise ConflictError("operation has more than one transcript")
        return None if not rows else self._from_row(rows[0])

    def add(self, transcript: Transcript) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO transcripts(
                    id, operation_id, input_artifact_id, owner_user_id, input_checksum,
                    cache_key, source, language, provider, model, duration_ms,
                    billed_duration_ms, cost_microunits, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(transcript.id),
                    str(transcript.operation_id),
                    str(transcript.input_artifact_id),
                    transcript.owner_user_id.value,
                    transcript.input_checksum,
                    transcript.cache_key,
                    transcript.source.value,
                    transcript.language,
                    transcript.provider,
                    transcript.model,
                    transcript.duration_ms,
                    transcript.billed_duration_ms,
                    transcript.cost_microunits,
                    _encode_time(transcript.created_at),
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO transcript_segments(
                    id, transcript_id, segment_index, start_ms, end_ms,
                    text, speaker, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        str(segment.id),
                        str(transcript.id),
                        segment.index,
                        segment.start_ms,
                        segment.end_ms,
                        segment.text,
                        segment.speaker,
                        segment.confidence,
                    )
                    for segment in transcript.segments
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("transcript could not be created") from error

    def list_for_input(self, artifact_id: ArtifactId) -> list[Transcript]:
        rows = self._connection.execute(
            """
            SELECT * FROM transcripts
            WHERE input_artifact_id = ?
            ORDER BY created_at, id
            """,
            (str(artifact_id),),
        ).fetchall()
        return [self._from_row(row) for row in rows]

    def _from_row(self, row: sqlite3.Row) -> Transcript:
        segment_rows = self._connection.execute(
            """
            SELECT * FROM transcript_segments
            WHERE transcript_id = ?
            ORDER BY segment_index
            """,
            (str(row["id"]),),
        ).fetchall()
        segments = tuple(
            TranscriptSegment(
                SegmentId.parse(str(segment["id"])),
                int(segment["segment_index"]),
                int(segment["start_ms"]),
                int(segment["end_ms"]),
                str(segment["text"]),
                None if segment["speaker"] is None else str(segment["speaker"]),
                None if segment["confidence"] is None else float(segment["confidence"]),
            )
            for segment in segment_rows
        )
        return Transcript(
            TranscriptId.parse(str(row["id"])),
            OperationId.parse(str(row["operation_id"])),
            ArtifactId.parse(str(row["input_artifact_id"])),
            UserId(int(row["owner_user_id"])),
            str(row["input_checksum"]),
            str(row["cache_key"]),
            TranscriptSource(str(row["source"])),
            str(row["language"]),
            str(row["provider"]),
            str(row["model"]),
            int(row["duration_ms"]),
            int(row["billed_duration_ms"]),
            int(row["cost_microunits"]),
            _decode_time(str(row["created_at"])),
            segments,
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


def _billing_account_from_row(row: sqlite3.Row) -> BillingAccount:
    return BillingAccount(
        UserId(int(row["user_id"])),
        str(row["plan_id"]),
        int(row["credits_available"]),
        int(row["credits_reserved"]),
        int(row["credits_spent"]),
        _decode_time(str(row["updated_at"])),
    )


def _credit_reservation_from_row(row: sqlite3.Row) -> CreditReservation:
    return CreditReservation(
        CreditReservationId.parse(str(row["id"])),
        OperationId.parse(str(row["operation_id"])),
        UserId(int(row["user_id"])),
        int(row["amount"]),
        ReservationStatus(str(row["status"])),
        _decode_time(str(row["created_at"])),
        _decode_time(str(row["updated_at"])),
    )


def _payment_event_from_row(row: sqlite3.Row) -> PaymentEvent:
    return PaymentEvent(
        str(row["provider_event_id"]),
        str(row["provider_charge_id"]),
        UserId(int(row["user_id"])),
        str(row["invoice_payload"]),
        str(row["currency"]),
        int(row["amount_stars"]),
        int(row["credits_granted"]),
        _decode_time(str(row["received_at"])),
    )


def _quota_counter_from_row(row: sqlite3.Row) -> QuotaCounter:
    return QuotaCounter(
        UserId(int(row["user_id"])),
        str(row["quota_key"]),
        str(row["period_key"]),
        int(row["used"]),
        int(row["limit_snapshot"]),
        _decode_time(str(row["updated_at"])),
    )


class SQLiteBillingRepository(BillingRepository):
    """Integer-only ledger stored inside the caller-owned transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get_account(self, user_id: UserId) -> BillingAccount | None:
        row = self._connection.execute(
            "SELECT * FROM billing_accounts WHERE user_id = ?",
            (user_id.value,),
        ).fetchone()
        return None if row is None else _billing_account_from_row(row)

    def add_account(self, account: BillingAccount) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO billing_accounts(
                    user_id, plan_id, credits_available, credits_reserved,
                    credits_spent, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    account.user_id.value,
                    account.plan_id,
                    account.credits_available,
                    account.credits_reserved,
                    account.credits_spent,
                    _encode_time(account.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("billing account could not be created") from error

    def save_account(self, account: BillingAccount, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE billing_accounts
            SET plan_id = ?, credits_available = ?, credits_reserved = ?,
                credits_spent = ?, updated_at = ?
            WHERE user_id = ? AND updated_at = ?
            """,
            (
                account.plan_id,
                account.credits_available,
                account.credits_reserved,
                account.credits_spent,
                _encode_time(account.updated_at),
                account.user_id.value,
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get_account(account.user_id) is None:
            raise NotFoundError("billing account does not exist")
        raise ConflictError("billing account was modified concurrently")

    def get_reservation(
        self,
        reservation_id: CreditReservationId,
    ) -> CreditReservation | None:
        row = self._connection.execute(
            "SELECT * FROM credit_reservations WHERE id = ?",
            (str(reservation_id),),
        ).fetchone()
        return None if row is None else _credit_reservation_from_row(row)

    def get_reservation_for_operation(
        self,
        operation_id: OperationId,
    ) -> CreditReservation | None:
        row = self._connection.execute(
            "SELECT * FROM credit_reservations WHERE operation_id = ?",
            (str(operation_id),),
        ).fetchone()
        return None if row is None else _credit_reservation_from_row(row)

    def add_reservation(self, reservation: CreditReservation) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO credit_reservations(
                    id, operation_id, user_id, amount, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(reservation.id),
                    str(reservation.operation_id),
                    reservation.user_id.value,
                    reservation.amount,
                    reservation.status.value,
                    _encode_time(reservation.created_at),
                    _encode_time(reservation.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("credit reservation could not be created") from error

    def save_reservation(
        self,
        reservation: CreditReservation,
        *,
        expected_updated_at: datetime,
    ) -> None:
        cursor = self._connection.execute(
            """
            UPDATE credit_reservations SET status = ?, updated_at = ?
            WHERE id = ? AND updated_at = ?
            """,
            (
                reservation.status.value,
                _encode_time(reservation.updated_at),
                str(reservation.id),
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        if self.get_reservation(reservation.id) is None:
            raise NotFoundError("credit reservation does not exist")
        raise ConflictError("credit reservation was modified concurrently")

    def list_reserved(self, *, limit: int) -> list[CreditReservation]:
        if isinstance(limit, bool) or limit <= 0:
            raise ValidationError("reservation query limit must be a positive integer")
        rows = self._connection.execute(
            """
            SELECT * FROM credit_reservations WHERE status = 'reserved'
            ORDER BY updated_at, id LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_credit_reservation_from_row(row) for row in rows]

    def list_reservations_for_user(self, user_id: UserId) -> list[CreditReservation]:
        rows = self._connection.execute(
            """
            SELECT * FROM credit_reservations WHERE user_id = ? ORDER BY created_at, id
            """,
            (user_id.value,),
        ).fetchall()
        return [_credit_reservation_from_row(row) for row in rows]

    def get_payment_event(self, provider_event_id: str) -> PaymentEvent | None:
        row = self._connection.execute(
            "SELECT * FROM payment_events WHERE provider_event_id = ?",
            (provider_event_id,),
        ).fetchone()
        return None if row is None else _payment_event_from_row(row)

    def add_payment_event(self, event: PaymentEvent) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO payment_events(
                    provider_event_id, provider_charge_id, user_id, invoice_payload,
                    currency, amount_stars, credits_granted, received_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.provider_event_id,
                    event.provider_charge_id,
                    event.user_id.value,
                    event.invoice_payload,
                    event.currency,
                    event.amount_stars,
                    event.credits_granted,
                    _encode_time(event.received_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("payment event could not be created") from error

    def list_payment_events_for_user(self, user_id: UserId) -> list[PaymentEvent]:
        rows = self._connection.execute(
            """
            SELECT * FROM payment_events WHERE user_id = ?
            ORDER BY received_at, provider_event_id
            """,
            (user_id.value,),
        ).fetchall()
        return [_payment_event_from_row(row) for row in rows]

    def get_quota(
        self,
        user_id: UserId,
        quota_key: str,
        period_key: str,
    ) -> QuotaCounter | None:
        row = self._connection.execute(
            """
            SELECT * FROM quota_counters
            WHERE user_id = ? AND quota_key = ? AND period_key = ?
            """,
            (user_id.value, quota_key, period_key),
        ).fetchone()
        return None if row is None else _quota_counter_from_row(row)

    def add_quota(self, counter: QuotaCounter) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO quota_counters(
                    user_id, quota_key, period_key, used, limit_snapshot, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    counter.user_id.value,
                    counter.quota_key,
                    counter.period_key,
                    counter.used,
                    counter.limit_snapshot,
                    _encode_time(counter.updated_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("quota counter could not be created") from error

    def save_quota(self, counter: QuotaCounter, *, expected_updated_at: datetime) -> None:
        cursor = self._connection.execute(
            """
            UPDATE quota_counters SET used = ?, limit_snapshot = ?, updated_at = ?
            WHERE user_id = ? AND quota_key = ? AND period_key = ? AND updated_at = ?
            """,
            (
                counter.used,
                counter.limit_snapshot,
                _encode_time(counter.updated_at),
                counter.user_id.value,
                counter.quota_key,
                counter.period_key,
                _encode_time(expected_updated_at),
            ),
        )
        if cursor.rowcount == 1:
            return
        existing = self.get_quota(counter.user_id, counter.quota_key, counter.period_key)
        if existing is None:
            raise NotFoundError("quota counter does not exist")
        raise ConflictError("quota counter was modified concurrently")

    def list_quotas_for_user(self, user_id: UserId) -> list[QuotaCounter]:
        rows = self._connection.execute(
            """
            SELECT * FROM quota_counters WHERE user_id = ?
            ORDER BY period_key, quota_key
            """,
            (user_id.value,),
        ).fetchall()
        return [_quota_counter_from_row(row) for row in rows]


def _operation_usage_from_row(row: sqlite3.Row) -> OperationUsage:
    return OperationUsage(
        OperationId.parse(str(row["operation_id"])),
        str(row["usage_key"]),
        str(row["provider"]),
        str(row["model"]),
        int(row["input_units"]),
        int(row["output_units"]),
        int(row["cost_microunits"]),
        _decode_time(str(row["recorded_at"])),
    )


class SQLiteOperationUsageRepository(OperationUsageRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, operation_id: OperationId, usage_key: str) -> OperationUsage | None:
        row = self._connection.execute(
            """
            SELECT * FROM operation_usage WHERE operation_id = ? AND usage_key = ?
            """,
            (str(operation_id), usage_key),
        ).fetchone()
        return None if row is None else _operation_usage_from_row(row)

    def get_or_add(self, usage: OperationUsage) -> tuple[OperationUsage, bool]:
        existing = self.get(usage.operation_id, usage.usage_key)
        if existing is not None:
            return existing, False
        try:
            self._connection.execute(
                """
                INSERT INTO operation_usage(
                    operation_id, usage_key, provider, model, input_units,
                    output_units, cost_microunits, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(usage.operation_id),
                    usage.usage_key,
                    usage.provider,
                    usage.model,
                    usage.input_units,
                    usage.output_units,
                    usage.cost_microunits,
                    _encode_time(usage.recorded_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError("operation usage could not be created") from error
        return usage, True

    def list_for_operation(self, operation_id: OperationId) -> list[OperationUsage]:
        rows = self._connection.execute(
            """
            SELECT * FROM operation_usage WHERE operation_id = ?
            ORDER BY recorded_at, usage_key
            """,
            (str(operation_id),),
        ).fetchall()
        return [_operation_usage_from_row(row) for row in rows]
