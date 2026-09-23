"""Persistence ports for operation lifecycle metadata."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from diva.core.artifacts import Artifact
from diva.core.events import OperationEvent
from diva.core.identifiers import ArtifactId, ChatId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation
from diva.core.sessions import Session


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


class ArtifactRepository(Protocol):
    def get(self, artifact_id: ArtifactId) -> Artifact | None: ...

    def get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact | None: ...

    def add(self, artifact: Artifact) -> None: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[Artifact]: ...

    def list_expired(self, *, at: datetime, limit: int) -> Sequence[Artifact]: ...

    def delete(self, artifact_id: ArtifactId, owner_user_id: UserId) -> bool: ...
