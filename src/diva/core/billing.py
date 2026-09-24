"""Integer-only billing, plan, quota and payment domain contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import CreditReservationId, OperationId, UserId
from diva.core.time import as_utc


def _positive_integer(value: int, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError(f"{field} must be a positive integer")


def _non_negative_integer(value: int, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError(f"{field} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class Plan:
    id: str
    title: str
    entitlements: frozenset[str]
    quotas: Mapping[str, int]
    queue_priority: int

    def __post_init__(self) -> None:
        plan_id = self.id.strip()
        title = self.title.strip()
        if not plan_id or not title:
            raise ValidationError("plan ID and title must not be empty")
        if any(not item.strip() for item in self.entitlements):
            raise ValidationError("plan entitlements must not be empty")
        invalid_quota = any(
            not key.strip() or not isinstance(value, int) or isinstance(value, bool) or value < 0
            for key, value in self.quotas.items()
        )
        if invalid_quota:
            raise ValidationError("plan quotas must contain non-negative integer limits")
        if (
            not isinstance(self.queue_priority, int)
            or isinstance(self.queue_priority, bool)
            or not 0 <= self.queue_priority <= 100
        ):
            raise ValidationError("plan queue priority must be between 0 and 100")
        object.__setattr__(self, "id", plan_id)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "entitlements", frozenset(self.entitlements))
        object.__setattr__(self, "quotas", MappingProxyType(dict(self.quotas)))

    def allows(self, entitlement: str) -> bool:
        return entitlement.strip() in self.entitlements


@dataclass(frozen=True, slots=True)
class CreditOffer:
    id: str
    title: str
    stars: int
    credits: int

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.title.strip():
            raise ValidationError("credit offer ID and title must not be empty")
        _positive_integer(self.stars, "offer stars")
        _positive_integer(self.credits, "offer credits")


@dataclass(frozen=True, slots=True)
class BillingAccount:
    user_id: UserId
    plan_id: str
    credits_available: int
    credits_reserved: int
    credits_spent: int
    updated_at: datetime

    def __post_init__(self) -> None:
        if not self.plan_id.strip():
            raise ValidationError("account plan ID must not be empty")
        _non_negative_integer(self.credits_available, "available credits")
        _non_negative_integer(self.credits_reserved, "reserved credits")
        _non_negative_integer(self.credits_spent, "spent credits")
        object.__setattr__(self, "updated_at", as_utc(self.updated_at))

    @classmethod
    def create(cls, user_id: UserId, *, plan_id: str, now: datetime) -> BillingAccount:
        return cls(user_id, plan_id, 0, 0, 0, now)

    def grant(self, amount: int, *, at: datetime) -> BillingAccount:
        _positive_integer(amount, "credit grant")
        return replace(self, credits_available=self.credits_available + amount, updated_at=at)

    def reserve(self, amount: int, *, at: datetime) -> BillingAccount:
        _positive_integer(amount, "credit reservation")
        if amount > self.credits_available:
            raise ConflictError("insufficient credits")
        return replace(
            self,
            credits_available=self.credits_available - amount,
            credits_reserved=self.credits_reserved + amount,
            updated_at=at,
        )

    def commit(self, amount: int, *, at: datetime) -> BillingAccount:
        _positive_integer(amount, "credit commit")
        if amount > self.credits_reserved:
            raise ConflictError("reserved credit balance is too small")
        return replace(
            self,
            credits_reserved=self.credits_reserved - amount,
            credits_spent=self.credits_spent + amount,
            updated_at=at,
        )

    def release(self, amount: int, *, at: datetime) -> BillingAccount:
        _positive_integer(amount, "credit release")
        if amount > self.credits_reserved:
            raise ConflictError("reserved credit balance is too small")
        return replace(
            self,
            credits_available=self.credits_available + amount,
            credits_reserved=self.credits_reserved - amount,
            updated_at=at,
        )


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    COMMITTED = "committed"
    RELEASED = "released"


@dataclass(frozen=True, slots=True)
class CreditReservation:
    id: CreditReservationId
    operation_id: OperationId
    user_id: UserId
    amount: int
    status: ReservationStatus
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        _positive_integer(self.amount, "reservation amount")
        created_at = as_utc(self.created_at)
        updated_at = as_utc(self.updated_at)
        if updated_at < created_at:
            raise ValidationError("reservation update must not precede creation")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)

    @classmethod
    def create(
        cls,
        reservation_id: CreditReservationId,
        operation_id: OperationId,
        user_id: UserId,
        amount: int,
        *,
        now: datetime,
    ) -> CreditReservation:
        return cls(
            reservation_id,
            operation_id,
            user_id,
            amount,
            ReservationStatus.RESERVED,
            now,
            now,
        )

    def commit(self, *, at: datetime) -> CreditReservation:
        if self.status is ReservationStatus.COMMITTED:
            return self
        if self.status is not ReservationStatus.RESERVED:
            raise ConflictError("released reservation cannot be committed")
        return replace(self, status=ReservationStatus.COMMITTED, updated_at=at)

    def release(self, *, at: datetime) -> CreditReservation:
        if self.status is ReservationStatus.RELEASED:
            return self
        if self.status is not ReservationStatus.RESERVED:
            raise ConflictError("committed reservation cannot be released")
        return replace(self, status=ReservationStatus.RELEASED, updated_at=at)


@dataclass(frozen=True, slots=True)
class PaymentEvent:
    provider_event_id: str
    provider_charge_id: str
    user_id: UserId
    invoice_payload: str
    currency: str
    amount_stars: int
    credits_granted: int
    received_at: datetime

    def __post_init__(self) -> None:
        if not self.provider_event_id.strip() or not self.provider_charge_id.strip():
            raise ValidationError("payment identifiers must not be empty")
        if not self.invoice_payload.strip():
            raise ValidationError("payment invoice payload must not be empty")
        if self.currency != "XTR":
            raise ValidationError("Telegram Stars payments must use XTR")
        _positive_integer(self.amount_stars, "payment stars")
        _positive_integer(self.credits_granted, "granted credits")
        object.__setattr__(self, "received_at", as_utc(self.received_at))


@dataclass(frozen=True, slots=True)
class QuotaCounter:
    user_id: UserId
    quota_key: str
    period_key: str
    used: int
    limit_snapshot: int
    updated_at: datetime

    def __post_init__(self) -> None:
        if not self.quota_key.strip() or not self.period_key.strip():
            raise ValidationError("quota and period keys must not be empty")
        _non_negative_integer(self.used, "quota usage")
        _non_negative_integer(self.limit_snapshot, "quota limit")
        if self.used > self.limit_snapshot:
            raise ValidationError("quota usage must not exceed its limit")
        object.__setattr__(self, "updated_at", as_utc(self.updated_at))

    def consume(self, amount: int, *, at: datetime) -> QuotaCounter:
        _positive_integer(amount, "quota consumption")
        if self.used + amount > self.limit_snapshot:
            raise ConflictError("quota exceeded")
        return replace(self, used=self.used + amount, updated_at=at)
