"""Operation lifecycle and its single authoritative state machine."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from diva.core.errors import InvalidOperationTransitionError, ValidationError
from diva.core.identifiers import OperationId, UserId
from diva.core.time import as_utc


class OperationStatus(StrEnum):
    """Persistable lifecycle states shared by every capability."""

    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    DELIVERING = "delivering"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in TERMINAL_STATUSES


TERMINAL_STATUSES: Final = frozenset(
    {OperationStatus.SUCCEEDED, OperationStatus.FAILED, OperationStatus.CANCELLED}
)

_ALLOWED_TRANSITIONS: Final[Mapping[OperationStatus, frozenset[OperationStatus]]] = (
    MappingProxyType(
        {
            OperationStatus.PENDING: frozenset(
                {OperationStatus.QUEUED, OperationStatus.FAILED, OperationStatus.CANCELLED}
            ),
            OperationStatus.QUEUED: frozenset(
                {OperationStatus.RUNNING, OperationStatus.FAILED, OperationStatus.CANCELLED}
            ),
            OperationStatus.RUNNING: frozenset(
                {
                    OperationStatus.DELIVERING,
                    OperationStatus.SUCCEEDED,
                    OperationStatus.FAILED,
                    OperationStatus.CANCELLED,
                }
            ),
            OperationStatus.DELIVERING: frozenset(
                {OperationStatus.SUCCEEDED, OperationStatus.FAILED, OperationStatus.CANCELLED}
            ),
            OperationStatus.SUCCEEDED: frozenset(),
            OperationStatus.FAILED: frozenset(),
            OperationStatus.CANCELLED: frozenset(),
        }
    )
)


@dataclass(frozen=True, slots=True)
class Operation:
    """Immutable snapshot of a user-requested capability execution."""

    id: OperationId
    owner_user_id: UserId
    capability_id: str
    idempotency_key: str
    status: OperationStatus
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        capability_id = self.capability_id.strip()
        idempotency_key = self.idempotency_key.strip()
        if not capability_id:
            raise ValidationError("capability ID must not be empty")
        if not idempotency_key:
            raise ValidationError("idempotency key must not be empty")

        created_at = as_utc(self.created_at)
        updated_at = as_utc(self.updated_at)
        if updated_at < created_at:
            raise ValidationError("updated_at must not precede created_at")

        object.__setattr__(self, "capability_id", capability_id)
        object.__setattr__(self, "idempotency_key", idempotency_key)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)

    @classmethod
    def create(
        cls,
        *,
        operation_id: OperationId,
        owner_user_id: UserId,
        capability_id: str,
        idempotency_key: str,
        now: datetime,
    ) -> Operation:
        """Create an operation in its only valid initial state."""
        return cls(
            id=operation_id,
            owner_user_id=owner_user_id,
            capability_id=capability_id,
            idempotency_key=idempotency_key,
            status=OperationStatus.PENDING,
            created_at=now,
            updated_at=now,
        )

    def can_transition_to(self, target: OperationStatus) -> bool:
        """Report whether a transition is valid, including idempotent repeats."""
        return target is self.status or target in _ALLOWED_TRANSITIONS[self.status]

    def transition_to(self, target: OperationStatus, *, at: datetime) -> Operation:
        """Return the next immutable snapshot or reject an invalid transition."""
        normalized_at = as_utc(at)
        if target is self.status:
            return self
        if target not in _ALLOWED_TRANSITIONS[self.status]:
            raise InvalidOperationTransitionError(f"cannot transition {self.status} to {target}")
        if normalized_at < self.updated_at:
            raise ValidationError("transition timestamp must not move backwards")
        return replace(self, status=target, updated_at=normalized_at)
