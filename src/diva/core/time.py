"""UTC time contracts for deterministic domain behavior."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from diva.core.errors import ValidationError


class Clock(Protocol):
    """Source of current time supplied at an application boundary."""

    def now(self) -> datetime:
        """Return a timezone-aware instant normalized to UTC."""
        ...


class SystemClock:
    """Production clock using the host's UTC system time."""

    def now(self) -> datetime:
        return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """Validate awareness and normalize an instant to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError("datetime must be timezone-aware")
    return value.astimezone(UTC)
