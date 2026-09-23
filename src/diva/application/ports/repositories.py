"""Persistence ports for operation lifecycle metadata."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from diva.core.events import OperationEvent
from diva.core.identifiers import OperationId
from diva.core.operations import Operation


class OperationRepository(Protocol):
    """Persist immutable operation snapshots with optimistic concurrency."""

    def get(self, operation_id: OperationId) -> Operation | None: ...

    def get_by_idempotency_key(self, idempotency_key: str) -> Operation | None: ...

    def get_or_add(self, operation: Operation) -> tuple[Operation, bool]:
        """Return the persisted operation and whether this call inserted it."""
        ...

    def save(self, operation: Operation, *, expected_updated_at: datetime) -> None: ...

    def list_unfinished(self) -> Sequence[Operation]: ...


class OperationEventRepository(Protocol):
    """Append-only storage for structured operation audit events."""

    def append(self, event: OperationEvent) -> None: ...

    def list_for_operation(self, operation_id: OperationId) -> Sequence[OperationEvent]: ...
