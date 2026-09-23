"""Structured, immutable events associated with an operation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from types import MappingProxyType

from diva.core.errors import ValidationError
from diva.core.identifiers import EventId, OperationId
from diva.core.time import as_utc

type EventValue = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class OperationEvent:
    """A persistable audit fact without user content or infrastructure objects."""

    id: EventId
    operation_id: OperationId
    event_type: str
    occurred_at: datetime
    data: Mapping[str, EventValue]

    def __post_init__(self) -> None:
        event_type = self.event_type.strip()
        if not event_type:
            raise ValidationError("event type must not be empty")
        if any(not isinstance(key, str) or not key.strip() for key in self.data):
            raise ValidationError("event data keys must not be empty")
        if any(
            not isinstance(value, (str, int, float, bool)) and value is not None
            for value in self.data.values()
        ):
            raise ValidationError("event data values must be JSON scalars")
        if any(isinstance(value, float) and not isfinite(value) for value in self.data.values()):
            raise ValidationError("event data numbers must be finite")

        object.__setattr__(self, "event_type", event_type)
        object.__setattr__(self, "occurred_at", as_utc(self.occurred_at))
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))
