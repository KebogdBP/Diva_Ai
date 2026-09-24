from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.core.billing import (
    BillingAccount,
    CreditOffer,
    CreditReservation,
    PaymentEvent,
    Plan,
    QuotaCounter,
    ReservationStatus,
)
from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import CreditReservationId, OperationId, UserId

NOW = datetime(2026, 9, 24, 15, tzinfo=UTC)
USER = UserId(42)
RESERVATION_ID = CreditReservationId(UUID("10000000-0000-4000-8000-000000000001"))
OPERATION_ID = OperationId(UUID("20000000-0000-4000-8000-000000000001"))


def test_plan_is_immutable_and_checks_entitlements() -> None:
    quotas = {"ai.monthly": 10}
    plan = Plan("pro", "Pro", frozenset({"ai"}), quotas, 50)
    quotas["ai.monthly"] = 99

    assert plan.allows("ai")
    assert not plan.allows("documents")
    assert plan.quotas == {"ai.monthly": 10}
    with pytest.raises(TypeError):
        plan.quotas["ai.monthly"] = 1  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        plan.id = "other"  # type: ignore[misc]


@pytest.mark.parametrize(
    "build",
    [
        lambda: Plan("", "Free", frozenset(), {}, 0),
        lambda: Plan("free", "Free", frozenset(), {"monthly": -1}, 0),
        lambda: Plan("free", "Free", frozenset(), {"monthly": 1.5}, 0),
        lambda: Plan("free", "Free", frozenset(), {}, 101),
        lambda: Plan("free", "Free", frozenset(), {}, 1.5),
        lambda: CreditOffer("credits", "Credits", 0, 1),
        lambda: CreditOffer("credits", "Credits", 1, True),
    ],
)
def test_plan_and_offer_reject_invalid_values(build) -> None:
    with pytest.raises(ValidationError):
        build()


def test_account_uses_integer_reserve_commit_and_release() -> None:
    account = BillingAccount.create(USER, plan_id="free", now=NOW).grant(20, at=NOW)
    reserved = account.reserve(8, at=NOW + timedelta(seconds=1))
    committed = reserved.commit(3, at=NOW + timedelta(seconds=2))
    released = committed.release(5, at=NOW + timedelta(seconds=3))

    assert (reserved.credits_available, reserved.credits_reserved) == (12, 8)
    assert (committed.credits_reserved, committed.credits_spent) == (5, 3)
    assert (released.credits_available, released.credits_reserved) == (17, 0)
    with pytest.raises(ConflictError, match="insufficient"):
        account.reserve(21, at=NOW)
    with pytest.raises(ValidationError):
        account.grant(1.5, at=NOW)  # type: ignore[arg-type]


def test_reservation_state_machine_is_idempotent_but_not_reversible() -> None:
    reservation = CreditReservation.create(
        RESERVATION_ID,
        OPERATION_ID,
        USER,
        4,
        now=NOW,
    )
    committed = reservation.commit(at=NOW + timedelta(seconds=1))

    assert committed.status is ReservationStatus.COMMITTED
    assert committed.commit(at=NOW + timedelta(days=1)) is committed
    with pytest.raises(ConflictError, match="cannot be released"):
        committed.release(at=NOW + timedelta(seconds=2))


def test_payment_requires_exact_stars_currency_and_integer_amounts() -> None:
    event = PaymentEvent("event-1", "charge-1", USER, "credits:small", "XTR", 50, 100, NOW)
    assert event.amount_stars == 50

    with pytest.raises(ValidationError, match="XTR"):
        PaymentEvent("event-2", "charge-2", USER, "credits:small", "USD", 50, 100, NOW)
    with pytest.raises(ValidationError, match="positive integer"):
        PaymentEvent("event-2", "charge-2", USER, "credits:small", "XTR", 50.0, 100, NOW)  # type: ignore[arg-type]


def test_quota_counter_stops_at_integer_limit() -> None:
    counter = QuotaCounter(USER, "ai.monthly", "2026-09", 8, 10, NOW)
    full = counter.consume(2, at=NOW)

    assert full.used == 10
    with pytest.raises(ConflictError, match="quota exceeded"):
        full.consume(1, at=NOW)
