"""Validated identifiers with explicit, injectable generation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Self
from uuid import UUID

from diva.core.errors import ValidationError

type UuidFactory = Callable[[], UUID]


@dataclass(frozen=True, slots=True)
class _UuidIdentifier:
    value: UUID

    def __post_init__(self) -> None:
        if self.value.version != 4:
            raise ValidationError("identifier must be a UUID version 4")

    @classmethod
    def new(cls, factory: UuidFactory) -> Self:
        """Create an identifier without hiding randomness from the caller."""
        return cls(factory())

    @classmethod
    def parse(cls, raw: str) -> Self:
        """Parse the canonical textual form of an identifier."""
        try:
            value = UUID(raw)
        except (AttributeError, TypeError, ValueError) as error:
            raise ValidationError("identifier must be a valid UUID") from error
        if str(value) != raw.lower():
            raise ValidationError("identifier must use canonical UUID format")
        return cls(value)

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class OperationId(_UuidIdentifier):
    """Globally unique operation identifier."""


@dataclass(frozen=True, slots=True)
class ArtifactId(_UuidIdentifier):
    """Globally unique immutable artifact identifier."""


@dataclass(frozen=True, slots=True)
class JobId(_UuidIdentifier):
    """Globally unique execution job identifier."""


@dataclass(frozen=True, slots=True)
class EventId(_UuidIdentifier):
    """Globally unique immutable audit event identifier."""


@dataclass(frozen=True, slots=True)
class TranscriptId(_UuidIdentifier):
    """Globally unique normalized transcript identifier."""


@dataclass(frozen=True, slots=True)
class SegmentId(_UuidIdentifier):
    """Globally unique transcript segment identifier."""


@dataclass(frozen=True, slots=True)
class CreditReservationId(_UuidIdentifier):
    """Globally unique credit reservation identifier."""


@dataclass(frozen=True, slots=True, order=True)
class ChatId:
    """Telegram-compatible private, group or channel chat identifier."""

    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or self.value == 0:
            raise ValidationError("chat ID must be a non-zero integer")

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True, order=True)
class UserId:
    """Stable internal representation of a Telegram-compatible user ID."""

    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or self.value <= 0:
            raise ValidationError("user ID must be a positive integer")

    def __str__(self) -> str:
        return str(self.value)
