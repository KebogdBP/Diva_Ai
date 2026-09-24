"""Application use cases exposed by the Telegram shell."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.ports.transactions import UnitOfWork
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import ForbiddenError, NotFoundError, ValidationError
from diva.core.identifiers import ChatId, JobId, OperationId, UserId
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
    cost_microunits: int = 0

    def __post_init__(self) -> None:
        if (
            not isinstance(self.cost_microunits, int)
            or isinstance(self.cost_microunits, bool)
            or self.cost_microunits < 0
        ):
            raise ValidationError("operation cost must be a non-negative integer")

    @classmethod
    def from_operation(
        cls,
        operation: Operation,
        *,
        cost_microunits: int = 0,
    ) -> OperationSummary:
        return cls(operation.id, operation.capability_id, operation.status, cost_microunits)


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


class JobCanceller(Protocol):
    async def cancel(self, job_id: JobId) -> bool: ...


class TelegramShellService(TelegramShell):
    """Coordinate shell commands without depending on the Telegram SDK."""

    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        clock: Clock,
        capabilities: CapabilityRegistry,
        job_canceller: JobCanceller | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._capabilities = capabilities
        self._job_canceller = job_canceller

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
        if self._job_canceller is not None:
            job_id = await asyncio.to_thread(self._job_to_cancel, user_id, operation_id)
            if job_id is not None:
                await self._job_canceller.cancel(job_id)
                return CancelOutcome.CANCELLED
        return await asyncio.to_thread(self._cancel_sync, user_id, operation_id)

    def _job_to_cancel(
        self,
        user_id: UserId,
        operation_id: OperationId | None,
    ) -> JobId | None:
        with self._unit_of_work_factory() as unit_of_work:
            operation = self._operation_to_cancel(unit_of_work, user_id, operation_id)
            if operation is None or operation.status.is_terminal:
                return None
            jobs = unit_of_work.jobs.list_for_operation(operation.id)
        return next((job.id for job in jobs if not job.status.is_terminal), None)

    def _start_sync(self, user_id: UserId, chat_id: ChatId) -> None:
        session = Session(user_id, chat_id, "ready", {}, self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.sessions.get_or_add(session)
            unit_of_work.commit()

    def _status_sync(self, user_id: UserId) -> OperationSummary | None:
        with self._unit_of_work_factory() as unit_of_work:
            operations = unit_of_work.operations.list_for_owner(user_id, limit=1)
            usage = (
                ()
                if not operations
                else unit_of_work.operation_usage.list_for_operation(operations[0].id)
            )
        if not operations:
            return None
        return OperationSummary.from_operation(
            operations[0],
            cost_microunits=sum(item.cost_microunits for item in usage),
        )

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
