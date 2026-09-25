"""Persistence ports for operation lifecycle metadata."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Protocol

from diva.core.artifacts import Artifact
from diva.core.billing import (
    BillingAccount,
    CreditReservation,
    PaymentEvent,
    QuotaCounter,
)
from diva.core.capabilities import ResourceClass
from diva.core.delivery import DeliveryRecord
from diva.core.events import OperationEvent
from diva.core.identifiers import (
    ArtifactId,
    ChatId,
    CreditReservationId,
    JobId,
    OperationId,
    TranscriptId,
    UserId,
)
from diva.core.jobs import Job, JobLease
from diva.core.operations import Operation
from diva.core.sessions import Session
from diva.core.transcripts import Transcript
from diva.core.usage import OperationUsage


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

    def get_for_operation(self, operation_id: OperationId) -> Transcript | None: ...

    def add(self, transcript: Transcript) -> None: ...

    def list_for_input(self, artifact_id: ArtifactId) -> Sequence[Transcript]: ...


class BillingRepository(Protocol):
    """Transactional account, credit, payment and quota persistence."""

    def get_account(self, user_id: UserId) -> BillingAccount | None: ...

    def add_account(self, account: BillingAccount) -> None: ...

    def save_account(self, account: BillingAccount, *, expected_updated_at: datetime) -> None: ...

    def get_reservation(self, reservation_id: CreditReservationId) -> CreditReservation | None: ...

    def get_reservation_for_operation(
        self,
        operation_id: OperationId,
    ) -> CreditReservation | None: ...

    def add_reservation(self, reservation: CreditReservation) -> None: ...

    def save_reservation(
        self,
        reservation: CreditReservation,
        *,
        expected_updated_at: datetime,
    ) -> None: ...

    def list_reserved(self, *, limit: int) -> Sequence[CreditReservation]: ...

    def list_reservations_for_user(self, user_id: UserId) -> Sequence[CreditReservation]: ...

    def get_payment_event(self, provider_event_id: str) -> PaymentEvent | None: ...

    def add_payment_event(self, event: PaymentEvent) -> None: ...

    def list_payment_events_for_user(self, user_id: UserId) -> Sequence[PaymentEvent]: ...

    def get_quota(
        self,
        user_id: UserId,
        quota_key: str,
        period_key: str,
    ) -> QuotaCounter | None: ...

    def add_quota(self, counter: QuotaCounter) -> None: ...

    def save_quota(self, counter: QuotaCounter, *, expected_updated_at: datetime) -> None: ...

    def list_quotas_for_user(self, user_id: UserId) -> Sequence[QuotaCounter]: ...


class OperationUsageRepository(Protocol):
    def get(self, operation_id: OperationId, usage_key: str) -> OperationUsage | None: ...

    def get_or_add(self, usage: OperationUsage) -> tuple[OperationUsage, bool]: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[OperationUsage]: ...
