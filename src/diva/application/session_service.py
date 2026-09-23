"""Application use cases exposed by the Telegram shell."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.ports.transactions import UnitOfWork
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import ForbiddenError, NotFoundError
from diva.core.identifiers import ChatId, OperationId, UserId
from diva.core.operations import Operation, OperationStatus
from diva.core.sessions import Session
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class OperationSummary:
    """Small read model safe for transport adapters."""

    operation_id: OperationId
    capability_id: str
    status: OperationStatus

    @classmethod
    def from_operation(cls, operation: Operation) -> OperationSummary:
        return cls(operation.id, operation.capability_id, operation.status)


class CancelOutcome(StrEnum):
    CANCELLED = "cancelled"
    NOTHING_TO_CANCEL = "nothing_to_cancel"
    ALREADY_FINISHED = "already_finished"


class TelegramShell(Protocol):
    """Async boundary used by Telegram handlers and their fakes."""

    async def start(self, user_id: UserId, chat_id: ChatId) -> None: ...

    async def enabled_capabilities(self) -> tuple[str, ...]: ...

    async def status(self, user_id: UserId) -> OperationSummary | None: ...

    async def cancel(
        self,
        user_id: UserId,
        operation_id: OperationId | None = None,
    ) -> CancelOutcome: ...


class TelegramShellService(TelegramShell):
    """Coordinate shell commands without depending on the Telegram SDK."""

    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        clock: Clock,
        capabilities: CapabilityRegistry,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._capabilities = capabilities

    async def start(self, user_id: UserId, chat_id: ChatId) -> None:
        await asyncio.to_thread(self._start_sync, user_id, chat_id)

    async def enabled_capabilities(self) -> tuple[str, ...]:
        return tuple(item.id for item in self._capabilities.all(enabled_only=True))

    async def status(self, user_id: UserId) -> OperationSummary | None:
        return await asyncio.to_thread(self._status_sync, user_id)

    async def cancel(
        self,
        user_id: UserId,
        operation_id: OperationId | None = None,
    ) -> CancelOutcome:
        return await asyncio.to_thread(self._cancel_sync, user_id, operation_id)

    def _start_sync(self, user_id: UserId, chat_id: ChatId) -> None:
        session = Session(user_id, chat_id, "ready", {}, self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.sessions.get_or_add(session)
            unit_of_work.commit()

    def _status_sync(self, user_id: UserId) -> OperationSummary | None:
        with self._unit_of_work_factory() as unit_of_work:
            operations = unit_of_work.operations.list_for_owner(user_id, limit=1)
        if not operations:
            return None
        return OperationSummary.from_operation(operations[0])

    def _cancel_sync(
        self,
        user_id: UserId,
        operation_id: OperationId | None,
    ) -> CancelOutcome:
        with self._unit_of_work_factory() as unit_of_work:
            operation = self._operation_to_cancel(unit_of_work, user_id, operation_id)
            if operation is None:
                return CancelOutcome.NOTHING_TO_CANCEL
            if operation.status.is_terminal:
                return CancelOutcome.ALREADY_FINISHED
            cancelled = operation.transition_to(OperationStatus.CANCELLED, at=self._clock.now())
            unit_of_work.operations.save(cancelled, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return CancelOutcome.CANCELLED

    @staticmethod
    def _operation_to_cancel(
        unit_of_work: UnitOfWork,
        user_id: UserId,
        operation_id: OperationId | None,
    ) -> Operation | None:
        if operation_id is None:
            operations = unit_of_work.operations.list_for_owner(
                user_id,
                limit=1,
                unfinished_only=True,
            )
            return operations[0] if operations else None

        operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("operation does not exist")
        if operation.owner_user_id != user_id:
            raise ForbiddenError("operation belongs to another user")
        return operation
