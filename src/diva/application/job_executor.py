"""Bounded, explicitly non-durable executor for the first single-process deployment."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, DivaError, ErrorCode, ValidationError
from diva.core.identifiers import JobId

type JobHandler = Callable[[], Awaitable[None]]


class ExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    status: ExecutionStatus
    error_code: ErrorCode | None = None


class InProcessJobExecutor:
    """Run bounded asyncio tasks; queued work is lost when the process exits."""

    durable: Final = False

    def __init__(self, concurrency: Mapping[ResourceClass, int]) -> None:
        if not concurrency:
            raise ValidationError("at least one resource class limit is required")
        if any(isinstance(limit, bool) or limit <= 0 for limit in concurrency.values()):
            raise ValidationError("resource class concurrency limits must be positive integers")
        self._semaphores = {
            resource_class: asyncio.Semaphore(limit)
            for resource_class, limit in concurrency.items()
        }
        self._tasks: dict[JobId, asyncio.Task[ExecutionOutcome]] = {}

    @property
    def active_count(self) -> int:
        return len(self._tasks)

    def submit(
        self,
        job_id: JobId,
        resource_class: ResourceClass,
        handler: JobHandler,
    ) -> asyncio.Task[ExecutionOutcome]:
        """Schedule work and return the task that owns its final outcome."""
        if resource_class not in self._semaphores:
            raise ValidationError(f"resource class has no concurrency limit: {resource_class}")
        if job_id in self._tasks:
            raise ConflictError(f"job is already active: {job_id}")
        task = asyncio.create_task(self._run(resource_class, handler))
        self._tasks[job_id] = task
        task.add_done_callback(lambda completed: self._forget(job_id, completed))
        return task

    def cancel(self, job_id: JobId) -> bool:
        """Request cooperative asyncio cancellation for active work."""
        task = self._tasks.get(job_id)
        return False if task is None else task.cancel()

    async def shutdown(self) -> None:
        """Cancel and await every active task before process shutdown."""
        tasks = tuple(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks)

    async def _run(
        self,
        resource_class: ResourceClass,
        handler: JobHandler,
    ) -> ExecutionOutcome:
        try:
            async with self._semaphores[resource_class]:
                await handler()
        except asyncio.CancelledError:
            return ExecutionOutcome(ExecutionStatus.CANCELLED)
        except DivaError as error:
            return ExecutionOutcome(ExecutionStatus.FAILED, error.code)
        except Exception:
            return ExecutionOutcome(ExecutionStatus.FAILED, ErrorCode.INTERNAL)
        return ExecutionOutcome(ExecutionStatus.SUCCEEDED)

    def _forget(
        self,
        job_id: JobId,
        _completed: asyncio.Task[ExecutionOutcome],
    ) -> None:
        del self._tasks[job_id]
