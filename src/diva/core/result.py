"""Explicit success/failure values for expected application outcomes."""

from __future__ import annotations

from dataclasses import dataclass

from diva.core.errors import DivaError


@dataclass(frozen=True, slots=True)
class Success[T]:
    """A successful result carrying its value."""

    value: T


@dataclass(frozen=True, slots=True)
class Failure[E: DivaError]:
    """An expected failure carrying a classified error."""

    error: E


type Result[T, E: DivaError] = Success[T] | Failure[E]
