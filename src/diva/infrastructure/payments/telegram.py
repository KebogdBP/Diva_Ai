"""Telegram Stars invoice adapter."""

from __future__ import annotations

from aiogram import Bot
from aiogram.types import LabeledPrice

from diva.application.ports.payments import StarsInvoice


class TelegramStarsInvoiceSender:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send(self, invoice: StarsInvoice) -> None:
        await self._bot.send_invoice(
            chat_id=invoice.chat_id.value,
            title=invoice.title,
            description=invoice.description,
            payload=invoice.payload,
            currency="XTR",
            prices=[LabeledPrice(label=invoice.label, amount=invoice.amount_stars)],
            # Telegram Stars requires an empty provider token.
            provider_token="",  # nosec B106
        )
