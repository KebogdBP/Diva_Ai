"""Persistence ports for operation lifecycle metadata."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Protocol

from diva.core.artifacts import Artifact
from diva.core.capabilities import ResourceClass
from diva.core.delivery import DeliveryRecord
from diva.core.events import OperationEvent
from diva.core.identifiers import (
    ArtifactId,
    ChatId,
    JobId,
    OperationId,
    TranscriptId,
    UserId,
)
from diva.core.jobs import Job, JobLease
from diva.core.operations import Operation
from diva.core.sessions import Session
from diva.core.transcripts import Transcript


class OperationRepository(Protocol):
    """Persist immutable operation snapshots with optimistic concurrency."""

    def get(self, operation_id: OperationId) -> Operation | None: ...

    def get_by_idempotency_key(self, idempotency_key: str) -> Operation | None: ...

    def get_or_add(self, operation: Operation) -> tuple[Operation, bool]:
        """Return the persisted operation and whether this call inserted it."""
        ...

    def save(self, operation: Operation, *, expected_updated_at: datetime) -> None: ...

    def list_unfinished(self) -> Sequence[Operation]: ...

    def list_for_owner(
        self,
        owner_user_id: UserId,
        *,
        limit: int,
        unfinished_only: bool = False,
    ) -> Sequence[Operation]: ...


class OperationEventRepository(Protocol):
    """Append-only storage for structured operation audit events."""

    def append(self, event: OperationEvent) -> None: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[OperationEvent]: ...


class SessionRepository(Protocol):
    def get(self, owner_user_id: UserId, chat_id: ChatId) -> Session | None: ...

    def get_or_add(self, session: Session) -> tuple[Session, bool]: ...

    def save(self, session: Session, *, expected_updated_at: datetime) -> None: ...


class JobRepository(Protocol):
    def get(self, job_id: JobId) -> Job | None: ...

    def add(self, job: Job) -> None: ...

    def save(self, job: Job, *, expected_updated_at: datetime) -> None: ...

    def list_unfinished(self) -> Sequence[Job]: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[Job]: ...

    def claim_next(
        self,
        *,
        queue: str,
        worker_id: str,
        at: datetime,
        lease_for: timedelta,
        per_user_limit: int,
        resource_limits: Mapping[ResourceClass, int],
    ) -> JobLease | None: ...

    def get_lease(self, job_id: JobId) -> JobLease | None: ...

    def heartbeat(
        self,
        job_id: JobId,
        *,
        worker_id: str,
        at: datetime,
        lease_for: timedelta,
    ) -> JobLease: ...

    def release_lease(self, job_id: JobId, *, worker_id: str) -> bool: ...

    def list_expired_leases(self, *, at: datetime, limit: int) -> Sequence[JobLease]: ...


class ArtifactRepository(Protocol):
    def get(self, artifact_id: ArtifactId) -> Artifact | None: ...

    def get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact | None: ...

    def add(self, artifact: Artifact) -> None: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[Artifact]: ...

    def list_expired(self, *, at: datetime, limit: int) -> Sequence[Artifact]: ...

    def delete(self, artifact_id: ArtifactId, owner_user_id: UserId) -> bool: ...


class DeliveryRepository(Protocol):
    def get(self, idempotency_key: str) -> DeliveryRecord | None: ...

    def get_or_add(self, record: DeliveryRecord) -> tuple[DeliveryRecord, bool]: ...

    def save(self, record: DeliveryRecord, *, expected_updated_at: datetime) -> None: ...


class TranscriptRepository(Protocol):
    def get(self, transcript_id: TranscriptId) -> Transcript | None: ...

    def get_by_cache_key(self, cache_key: str) -> Transcript | None: ...

    def add(self, transcript: Transcript) -> None: ...

    def list_for_input(self, artifact_id: ArtifactId) -> Sequence[Transcript]: ...
