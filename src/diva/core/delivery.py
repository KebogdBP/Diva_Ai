"""Idempotent delivery records shared by durable workers and adapters."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import OperationId
from diva.core.time import as_utc


class DeliveryStatus(StrEnum):
    RESERVED = "reserved"
    SUCCEEDED = "succeeded"


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    idempotency_key: str
    operation_id: OperationId
    target: str
    status: DeliveryStatus
    created_at: datetime
    updated_at: datetime
    external_id: str | None = None

    def __post_init__(self) -> None:
        key = self.idempotency_key.strip()
        target = self.target.strip()
        created_at = as_utc(self.created_at)
        updated_at = as_utc(self.updated_at)
        if not key or not target:
            raise ValidationError("delivery key and target must not be empty")
        if updated_at < created_at:
            raise ValidationError("delivery updated_at must not precede created_at")
        if self.status is DeliveryStatus.SUCCEEDED:
            if self.external_id is None or not self.external_id.strip():
                raise ValidationError("successful delivery requires an external ID")
        elif self.external_id is not None:
            raise ValidationError("reserved delivery must not have an external ID")
        object.__setattr__(self, "idempotency_key", key)
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)
        if self.external_id is not None:
            object.__setattr__(self, "external_id", self.external_id.strip())

    @classmethod
    def reserve(
        cls,
        idempotency_key: str,
        operation_id: OperationId,
        target: str,
        *,
        now: datetime,
    ) -> DeliveryRecord:
        return cls(
            idempotency_key,
            operation_id,
            target,
            DeliveryStatus.RESERVED,
            now,
            now,
        )

    def succeed(self, external_id: str, *, at: datetime) -> DeliveryRecord:
        if self.status is DeliveryStatus.SUCCEEDED:
            if self.external_id != external_id.strip():
                raise ConflictError("delivery already succeeded with another external ID")
            return self
        normalized_at = as_utc(at)
        if normalized_at < self.updated_at:
            raise ValidationError("delivery timestamp must not move backwards")
        return replace(
            self,
            status=DeliveryStatus.SUCCEEDED,
            external_id=external_id,
            updated_at=normalized_at,
        )
