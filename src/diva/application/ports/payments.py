"""Payment-provider boundaries used by billing interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId


@dataclass(frozen=True, slots=True)
class StarsInvoice:
    chat_id: ChatId
    title: str
    description: str
    payload: str
    label: str
    amount_stars: int

    def __post_init__(self) -> None:
        if not all(
            item.strip() for item in (self.title, self.description, self.payload, self.label)
        ):
            raise ValidationError("invoice text fields must not be empty")
        if (
            not isinstance(self.amount_stars, int)
            or isinstance(self.amount_stars, bool)
            or self.amount_stars <= 0
        ):
            raise ValidationError("invoice Stars amount must be a positive integer")


class StarsInvoiceSender(Protocol):
    async def send(self, invoice: StarsInvoice) -> None: ...
