from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

from diva.application.billing import DEFAULT_OFFERS, DEFAULT_PLANS, PaymentReceipt
from diva.application.ports.payments import StarsInvoice
from diva.core.billing import BillingAccount, PaymentEvent
from diva.core.identifiers import ChatId, UserId
from diva.infrastructure.payments.telegram import TelegramStarsInvoiceSender
from diva.interfaces.telegram.billing_router import (
    build_billing_router,
    handle_buy,
    handle_payment_support,
    handle_plans,
    handle_pre_checkout,
    handle_successful_payment,
)
from diva.interfaces.telegram.presenters import RussianPresenter

NOW = datetime(2026, 9, 24, 17, tzinfo=UTC)
USER = UserId(42)


@dataclass
class FakeBilling:
    valid: bool = True
    credited: bool = True
    recorded: list[dict[str, object]] = field(default_factory=list)

    @property
    def plans(self):
        return tuple(DEFAULT_PLANS.values())

    @property
    def offers(self):
        return tuple(DEFAULT_OFFERS.values())

    def account(self, user_id: UserId) -> BillingAccount:
        return BillingAccount.create(user_id, plan_id="free", now=NOW)

    def credit_offer(self, offer_id: str):
        return DEFAULT_OFFERS[offer_id]

    def invoice_payload(self, user_id: UserId, offer_id: str) -> str:
        return f"diva:v1:{user_id.value}:{offer_id}"

    def validate_checkout(
        self,
        user_id: UserId,
        payload: str,
        currency: str,
        amount: int,
    ) -> None:
        if not self.valid:
            from diva.core.errors import ValidationError

            raise ValidationError("tampered")

    def record_payment(self, **values: object) -> PaymentReceipt:
        self.recorded.append(values)
        event = PaymentEvent(
            str(values["provider_event_id"]),
            str(values["provider_charge_id"]),
            values["user_id"],  # type: ignore[arg-type]
            str(values["invoice_payload"]),
            str(values["currency"]),
            int(values["amount_stars"]),
            100,
            NOW,
        )
        return PaymentReceipt(event, self.credited)


@dataclass
class FakeInvoices:
    sent: list[StarsInvoice] = field(default_factory=list)

    async def send(self, invoice: StarsInvoice) -> None:
        self.sent.append(invoice)


def message(*, payment: object | None = None) -> Any:
    return type(
        "FakeMessage",
        (),
        {"answer": AsyncMock(), "successful_payment": payment, "text": ""},
    )()


def test_plans_buy_and_support_handlers() -> None:
    billing = FakeBilling()
    invoices = FakeInvoices()
    plans_message = message()
    buy_message = message()
    support_message = message()

    asyncio.run(handle_plans(plans_message, billing, USER))  # type: ignore[arg-type]
    asyncio.run(
        handle_buy(
            buy_message,
            billing,  # type: ignore[arg-type]
            invoices,
            USER,
            ChatId(100),
            "starter",
        )
    )
    asyncio.run(handle_payment_support(support_message))

    assert "Я проверила ваш план: free" in plans_message.answer.await_args.args[0]
    assert invoices.sent[0].amount_stars == 50
    assert invoices.sent[0].payload == "diva:v1:42:starter"
    assert "ID" not in support_message.answer.await_args.args[0]
    assert "администратору" in support_message.answer.await_args.args[0]


def test_pre_checkout_accepts_exact_offer_and_rejects_tampering() -> None:
    accepted = type(
        "Checkout",
        (),
        {
            "invoice_payload": "diva:v1:42:starter",
            "currency": "XTR",
            "total_amount": 50,
            "answer": AsyncMock(),
        },
    )()
    rejected = type(
        "Checkout",
        (),
        {
            "invoice_payload": "changed",
            "currency": "XTR",
            "total_amount": 50,
            "answer": AsyncMock(),
        },
    )()

    asyncio.run(handle_pre_checkout(accepted, FakeBilling(), USER))  # type: ignore[arg-type]
    asyncio.run(handle_pre_checkout(rejected, FakeBilling(valid=False), USER))  # type: ignore[arg-type]

    accepted.answer.assert_awaited_once_with(ok=True)
    assert rejected.answer.await_args.kwargs["ok"] is False


def test_successful_payment_maps_charge_and_replay_result() -> None:
    payment = type(
        "Payment",
        (),
        {
            "telegram_payment_charge_id": "charge-1",
            "invoice_payload": "diva:v1:42:starter",
            "currency": "XTR",
            "total_amount": 50,
        },
    )()
    first_billing = FakeBilling()
    first_message = message(payment=payment)
    replay_message = message(payment=payment)

    asyncio.run(handle_successful_payment(first_message, first_billing, USER))  # type: ignore[arg-type]
    asyncio.run(
        handle_successful_payment(
            replay_message,
            FakeBilling(credited=False),  # type: ignore[arg-type]
            USER,
        )
    )

    assert first_billing.recorded[0]["provider_event_id"] == "telegram:charge-1"
    assert "Я начислила 100" in first_message.answer.await_args.args[0]
    assert "уже учла" in replay_message.answer.await_args.args[0]


def test_telegram_invoice_adapter_uses_stars_contract() -> None:
    bot = type("Bot", (), {"send_invoice": AsyncMock()})()
    invoice = StarsInvoice(
        ChatId(100),
        "Diva AI credits",
        "100 credits",
        "diva:v1:42:starter",
        "Starter",
        50,
    )

    asyncio.run(TelegramStarsInvoiceSender(bot).send(invoice))  # type: ignore[arg-type]

    kwargs = bot.send_invoice.await_args.kwargs
    assert kwargs["currency"] == "XTR"
    assert kwargs["provider_token"] == ""
    assert len(kwargs["prices"]) == 1
    assert kwargs["prices"][0].amount == 50


def test_billing_router_registers_commands_payment_and_middleware() -> None:
    router = build_billing_router(
        FakeBilling(),  # type: ignore[arg-type]
        FakeInvoices(),
        RussianPresenter(),
    )

    assert router.name == "billing"
    assert len(router.message.handlers) == 4
    assert len(router.pre_checkout_query.handlers) == 1
