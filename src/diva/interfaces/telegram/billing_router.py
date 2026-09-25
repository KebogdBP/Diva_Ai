# ruff: noqa: RUF001
"""Telegram Stars transport boundary for plans and credit purchases."""

from __future__ import annotations

import asyncio

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message, PreCheckoutQuery

from diva.application.billing import BillingService, PaymentReceipt
from diva.application.ports.payments import StarsInvoice, StarsInvoiceSender
from diva.core.errors import DivaError, ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter


async def handle_plans(message: Message, billing: BillingService, user_id: UserId) -> None:
    account = await asyncio.to_thread(billing.account, user_id)
    plans = "\n".join(
        f"• {plan.title} ({plan.id}), приоритет {plan.queue_priority}" for plan in billing.plans
    )
    offers = "\n".join(
        f"• /buy {offer.id} — {offer.credits} кредитов за {offer.stars} ⭐"
        for offer in billing.offers
    )
    await message.answer(
        f"💎 Я проверила ваш план: {account.plan_id}\n"
        f"Кредиты: {account.credits_available} доступно, "
        f"{account.credits_reserved} зарезервировано\n\n"
        f"✨ Планы:\n{plans}\n\n⭐ Пакеты кредитов:\n{offers}"
    )


async def handle_buy(
    message: Message,
    billing: BillingService,
    invoices: StarsInvoiceSender,
    user_id: UserId,
    chat_id: ChatId,
    offer_id: str,
) -> None:
    offer = billing.credit_offer(offer_id)
    await invoices.send(
        StarsInvoice(
            chat_id,
            "Diva AI credits",
            f"{offer.credits} credits for Diva AI operations",
            billing.invoice_payload(user_id, offer.id),
            offer.title,
            offer.stars,
        )
    )
    await message.answer(
        "⭐ Я подготовила счёт. Telegram начислит кредиты только после успешной оплаты."
    )


async def handle_pre_checkout(
    query: PreCheckoutQuery,
    billing: BillingService,
    user_id: UserId,
) -> None:
    try:
        billing.validate_checkout(
            user_id,
            query.invoice_payload,
            query.currency,
            query.total_amount,
        )
    except DivaError:
        await query.answer(ok=False, error_message="Счёт устарел. Попросите меня создать новый 💜")
        return
    await query.answer(ok=True)


async def handle_successful_payment(
    message: Message,
    billing: BillingService,
    user_id: UserId,
) -> PaymentReceipt:
    payment = message.successful_payment
    if payment is None:
        raise ValidationError("message has no successful payment")
    receipt = await asyncio.to_thread(
        billing.record_payment,
        provider_event_id=f"telegram:{payment.telegram_payment_charge_id}",
        provider_charge_id=payment.telegram_payment_charge_id,
        user_id=user_id,
        invoice_payload=payment.invoice_payload,
        currency=payment.currency,
        amount_stars=payment.total_amount,
    )
    if receipt.credited:
        await message.answer(
            f"🎉 Оплата подтверждена! Я начислила {receipt.event.credits_granted} кредитов."
        )
    else:
        await message.answer("💜 Я уже учла эту оплату ранее.")
    return receipt


async def handle_payment_support(message: Message) -> None:
    await message.answer(
        "🛟 Если нужна помощь с оплатой, отправьте ID платежа администратору бота. "
        "Пожалуйста, не отправляйте содержимое файлов или токены 🔐"
    )


def build_billing_router(
    billing: BillingService,
    invoices: StarsInvoiceSender,
    presenter: RussianPresenter,
) -> Router:
    router = Router(name="billing")

    async def plans(message: Message, user_id: UserId) -> None:
        await handle_plans(message, billing, user_id)

    async def buy(
        message: Message,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) != 2:
            await message.answer("💎 Выберите пакет: /buy starter или /buy value")
            return
        await handle_buy(message, billing, invoices, user_id, chat_id, parts[1])

    async def pre_checkout(query: PreCheckoutQuery, user_id: UserId) -> None:
        await handle_pre_checkout(query, billing, user_id)

    async def successful_payment(message: Message, user_id: UserId) -> None:
        await handle_successful_payment(message, billing, user_id)

    router.message.register(plans, Command("plans"))
    router.message.register(buy, Command("buy"))
    router.message.register(handle_payment_support, Command("paysupport"))
    router.pre_checkout_query.register(pre_checkout)
    router.message.register(successful_payment, F.successful_payment)

    for observer in (router.message, router.pre_checkout_query):
        observer.outer_middleware(ErrorBoundaryMiddleware(presenter))
        observer.outer_middleware(CorrelationMiddleware())
        observer.outer_middleware(UserContextMiddleware())
    return router
