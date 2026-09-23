"""Infrastructure-neutral Telegram conversation session metadata."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.core.time import as_utc


@dataclass(frozen=True, slots=True)
class Session:
    """Immutable snapshot of one user's state inside one Telegram chat."""

    owner_user_id: UserId
    chat_id: ChatId
    state: str
    data: Mapping[str, str]
    updated_at: datetime

    def __post_init__(self) -> None:
        state = self.state.strip()
        if not state:
            raise ValidationError("session state must not be empty")
        if any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, str)
            for key, value in self.data.items()
        ):
            raise ValidationError("session data must contain non-empty string keys and values")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))
        object.__setattr__(self, "updated_at", as_utc(self.updated_at))
