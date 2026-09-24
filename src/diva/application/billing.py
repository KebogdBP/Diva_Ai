"""Transactional billing use cases independent of Telegram and payment providers."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType

from diva.application.ports.repositories import BillingRepository
from diva.application.ports.transactions import UnitOfWork
from diva.core.billing import (
    BillingAccount,
    CreditOffer,
    CreditReservation,
    PaymentEvent,
    Plan,
    QuotaCounter,
    ReservationStatus,
)
from diva.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from diva.core.identifiers import CreditReservationId, OperationId, UserId, UuidFactory
from diva.core.operations import OperationStatus
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


FREE_PLAN = Plan(
    "free",
    "Free",
    frozenset({"media", "images", "documents", "transcription", "knowledge"}),
    {"external_ai.monthly": 20},
    0,
)
PRO_PLAN = Plan(
    "pro",
    "Pro",
    FREE_PLAN.entitlements | {"advanced_ai"},
    {"external_ai.monthly": 500},
    50,
)
DEFAULT_PLANS: Mapping[str, Plan] = MappingProxyType({"free": FREE_PLAN, "pro": PRO_PLAN})
DEFAULT_OFFERS: Mapping[str, CreditOffer] = MappingProxyType(
    {
        "starter": CreditOffer("starter", "100 credits", 50, 100),
        "value": CreditOffer("value", "500 credits", 200, 500),
    }
)


@dataclass(frozen=True, slots=True)
class PaymentReceipt:
    event: PaymentEvent
    credited: bool


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    inspected: int
    committed: int
    released: int
    pending: int


@dataclass(frozen=True, slots=True)
class SupportDiagnostics:
    user_id: UserId
    plan_id: str
    credits_available: int
    credits_reserved: int
    credits_spent: int
    reservation_counts: Mapping[str, int]
    payment_event_count: int
    quota_usage: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "reservation_counts",
            MappingProxyType(dict(self.reservation_counts)),
        )
        object.__setattr__(self, "quota_usage", MappingProxyType(dict(self.quota_usage)))


class BillingService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        plans: Mapping[str, Plan] = DEFAULT_PLANS,
        offers: Mapping[str, CreditOffer] = DEFAULT_OFFERS,
        default_plan_id: str = "free",
    ) -> None:
        if default_plan_id not in plans:
            raise ValidationError("default billing plan does not exist")
        if set(plans) != {plan.id for plan in plans.values()}:
            raise ValidationError("billing plan keys must match plan IDs")
        if set(offers) != {offer.id for offer in offers.values()}:
            raise ValidationError("credit offer keys must match offer IDs")
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._plans = MappingProxyType(dict(plans))
        self._offers = MappingProxyType(dict(offers))
        self._default_plan_id = default_plan_id

    @property
    def plans(self) -> Sequence[Plan]:
        return tuple(self._plans.values())

    @property
    def offers(self) -> Sequence[CreditOffer]:
        return tuple(self._offers.values())

    def account(self, user_id: UserId) -> BillingAccount:
        with self._unit_of_work_factory() as unit_of_work:
            account = self._account(unit_of_work.billing, user_id)
            unit_of_work.commit()
        return account

    def change_plan(self, user_id: UserId, plan_id: str) -> BillingAccount:
        normalized = plan_id.strip()
        if normalized not in self._plans:
            raise NotFoundError("billing plan does not exist")
        with self._unit_of_work_factory() as unit_of_work:
            current = self._account(unit_of_work.billing, user_id)
            updated = replace(current, plan_id=normalized, updated_at=self._clock.now())
            unit_of_work.billing.save_account(updated, expected_updated_at=current.updated_at)
            unit_of_work.commit()
        return updated

    def require_entitlement(self, user_id: UserId, entitlement: str) -> Plan:
        account = self.account(user_id)
        plan = self._plans[account.plan_id]
        if not plan.allows(entitlement):
            raise ForbiddenError("current plan does not include this capability")
        return plan

    def queue_priority(self, user_id: UserId) -> int:
        account = self.account(user_id)
        return self._plans[account.plan_id].queue_priority

    def queue_priority_in(self, repository: BillingRepository, user_id: UserId) -> int:
        account = self._account(repository, user_id)
        return self._plans[account.plan_id].queue_priority

    def invoice_payload(self, user_id: UserId, offer_id: str) -> str:
        offer = self._offer(offer_id)
        return f"diva:v1:{user_id.value}:{offer.id}"

    def credit_offer(self, offer_id: str) -> CreditOffer:
        return self._offer(offer_id)

    def validate_checkout(
        self,
        user_id: UserId,
        invoice_payload: str,
        currency: str,
        amount_stars: int,
    ) -> CreditOffer:
        offer = self._offer_from_payload(user_id, invoice_payload)
        if currency != "XTR" or amount_stars != offer.stars:
            raise ValidationError("payment does not match the invoiced Stars offer")
        return offer

    def record_payment(
        self,
        *,
        provider_event_id: str,
        provider_charge_id: str,
        user_id: UserId,
        invoice_payload: str,
        currency: str,
        amount_stars: int,
    ) -> PaymentReceipt:
        offer = self.validate_checkout(user_id, invoice_payload, currency, amount_stars)
        event = PaymentEvent(
            provider_event_id,
            provider_charge_id,
            user_id,
            invoice_payload,
            currency,
            amount_stars,
            offer.credits,
            self._clock.now(),
        )
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.billing.get_payment_event(provider_event_id)
            if existing is not None:
                if not _same_payment(existing, event):
                    raise ConflictError("payment event ID was reused with different data")
                unit_of_work.commit()
                return PaymentReceipt(existing, False)
            account = self._account(unit_of_work.billing, user_id)
            credited = replace(
                account.grant(offer.credits, at=self._clock.now()),
                plan_id="pro",
            )
            unit_of_work.billing.add_payment_event(event)
            unit_of_work.billing.save_account(
                credited,
                expected_updated_at=account.updated_at,
            )
            unit_of_work.commit()
        return PaymentReceipt(event, True)

    def reserve(
        self,
        user_id: UserId,
        operation_id: OperationId,
        amount: int,
    ) -> CreditReservation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
            if operation is None:
                raise NotFoundError("credit reservation operation does not exist")
            if operation.owner_user_id != user_id:
                raise ForbiddenError("operation belongs to another user")
            existing = unit_of_work.billing.get_reservation_for_operation(operation_id)
            if existing is not None:
                if existing.user_id != user_id or existing.amount != amount:
                    raise ConflictError("operation already has a different reservation")
                unit_of_work.commit()
                return existing
            account = self._account(unit_of_work.billing, user_id)
            now = self._clock.now()
            updated = account.reserve(amount, at=now)
            reservation = CreditReservation.create(
                CreditReservationId.new(self._uuid_factory),
                operation_id,
                user_id,
                amount,
                now=now,
            )
            unit_of_work.billing.save_account(updated, expected_updated_at=account.updated_at)
            unit_of_work.billing.add_reservation(reservation)
            unit_of_work.commit()
        return reservation

    def commit(self, operation_id: OperationId) -> CreditReservation:
        return self._settle(operation_id, commit=True)

    def release(self, operation_id: OperationId) -> CreditReservation:
        return self._settle(operation_id, commit=False)

    def consume_quota(
        self,
        user_id: UserId,
        quota_key: str,
        period_key: str,
        *,
        amount: int = 1,
    ) -> QuotaCounter:
        with self._unit_of_work_factory() as unit_of_work:
            account = self._account(unit_of_work.billing, user_id)
            plan = self._plans[account.plan_id]
            limit = plan.quotas.get(quota_key)
            if limit is None:
                raise ForbiddenError("current plan does not include this quota")
            current = unit_of_work.billing.get_quota(user_id, quota_key, period_key)
            if current is None:
                initial = QuotaCounter(user_id, quota_key, period_key, 0, limit, self._clock.now())
                updated = initial.consume(amount, at=self._clock.now())
                unit_of_work.billing.add_quota(updated)
            else:
                updated = current.consume(amount, at=self._clock.now())
                unit_of_work.billing.save_quota(updated, expected_updated_at=current.updated_at)
            unit_of_work.commit()
        return updated

    def reconcile(self, *, limit: int = 100) -> ReconciliationReport:
        committed = released = pending = 0
        with self._unit_of_work_factory() as unit_of_work:
            reservations = unit_of_work.billing.list_reserved(limit=limit)
            for reservation in reservations:
                operation = unit_of_work.operations.get(reservation.operation_id)
                if operation is not None and operation.status is OperationStatus.SUCCEEDED:
                    self._settle_in_transaction(unit_of_work.billing, reservation, commit=True)
                    committed += 1
                elif operation is None or operation.status in {
                    OperationStatus.FAILED,
                    OperationStatus.CANCELLED,
                }:
                    self._settle_in_transaction(unit_of_work.billing, reservation, commit=False)
                    released += 1
                else:
                    pending += 1
            unit_of_work.commit()
        return ReconciliationReport(len(reservations), committed, released, pending)

    def settle_terminal(
        self,
        repository: BillingRepository,
        operation_id: OperationId,
        status: OperationStatus,
    ) -> CreditReservation | None:
        """Settle a reservation atomically with a terminal operation transition."""
        reservation = repository.get_reservation_for_operation(operation_id)
        if reservation is None:
            return None
        if status is OperationStatus.SUCCEEDED:
            return self._settle_in_transaction(repository, reservation, commit=True)
        if status in {OperationStatus.FAILED, OperationStatus.CANCELLED}:
            return self._settle_in_transaction(repository, reservation, commit=False)
        raise ValidationError("billing settlement requires a terminal operation status")

    def support_diagnostics(self, user_id: UserId) -> SupportDiagnostics:
        with self._unit_of_work_factory() as unit_of_work:
            account = self._account(unit_of_work.billing, user_id)
            reservations = unit_of_work.billing.list_reservations_for_user(user_id)
            payments = unit_of_work.billing.list_payment_events_for_user(user_id)
            quotas = unit_of_work.billing.list_quotas_for_user(user_id)
            unit_of_work.commit()
        counts = Counter(item.status.value for item in reservations)
        quota_usage = {
            f"{item.period_key}:{item.quota_key}": f"{item.used}/{item.limit_snapshot}"
            for item in quotas
        }
        return SupportDiagnostics(
            user_id,
            account.plan_id,
            account.credits_available,
            account.credits_reserved,
            account.credits_spent,
            counts,
            len(payments),
            quota_usage,
        )

    def _settle(self, operation_id: OperationId, *, commit: bool) -> CreditReservation:
        with self._unit_of_work_factory() as unit_of_work:
            reservation = unit_of_work.billing.get_reservation_for_operation(operation_id)
            if reservation is None:
                raise NotFoundError("credit reservation does not exist")
            result = self._settle_in_transaction(unit_of_work.billing, reservation, commit=commit)
            unit_of_work.commit()
        return result

    def _settle_in_transaction(
        self,
        repository: BillingRepository,
        reservation: CreditReservation,
        *,
        commit: bool,
    ) -> CreditReservation:
        target = ReservationStatus.COMMITTED if commit else ReservationStatus.RELEASED
        if reservation.status is target:
            return reservation
        now = self._clock.now()
        account = repository.get_account(reservation.user_id)
        if account is None:
            raise NotFoundError("reservation billing account does not exist")
        settled = reservation.commit(at=now) if commit else reservation.release(at=now)
        updated_account = (
            account.commit(reservation.amount, at=now)
            if commit
            else account.release(reservation.amount, at=now)
        )
        repository.save_account(updated_account, expected_updated_at=account.updated_at)
        repository.save_reservation(settled, expected_updated_at=reservation.updated_at)
        return settled

    def _account(self, repository: BillingRepository, user_id: UserId) -> BillingAccount:
        account = repository.get_account(user_id)
        if account is not None:
            if account.plan_id not in self._plans:
                raise ConflictError("billing account references an unknown plan")
            return account
        account = BillingAccount.create(
            user_id,
            plan_id=self._default_plan_id,
            now=self._clock.now(),
        )
        repository.add_account(account)
        return account

    def _offer(self, offer_id: str) -> CreditOffer:
        try:
            return self._offers[offer_id.strip()]
        except KeyError as error:
            raise NotFoundError("credit offer does not exist") from error

    def _offer_from_payload(self, user_id: UserId, payload: str) -> CreditOffer:
        parts = payload.split(":")
        if len(parts) != 4 or parts[:2] != ["diva", "v1"] or parts[2] != str(user_id.value):
            raise ValidationError("payment invoice payload is invalid")
        return self._offer(parts[3])


def _same_payment(left: PaymentEvent, right: PaymentEvent) -> bool:
    return (
        left.provider_event_id == right.provider_event_id
        and left.provider_charge_id == right.provider_charge_id
        and left.user_id == right.user_id
        and left.invoice_payload == right.invoice_payload
        and left.currency == right.currency
        and left.amount_stars == right.amount_stars
        and left.credits_granted == right.credits_granted
    )
