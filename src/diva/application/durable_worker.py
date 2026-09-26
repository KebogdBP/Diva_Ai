"""Async worker loop over durable leased jobs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress

from diva.application.durable_jobs import ClaimPolicy, DurableJobService, FailureDisposition
from diva.application.ports.telemetry import JobTelemetry, NoOpJobTelemetry
from diva.core.errors import TemporaryUnavailableError, ValidationError
from diva.core.identifiers import JobId
from diva.core.jobs import Job, JobLease

type DurableJobHandler = Callable[[Job], Awaitable[None]]
type FailureObserver = Callable[[Job, BaseException], Awaitable[None]]


class DurableJobController:
    """Route cancellation to an active task or its persisted queued job."""

    def __init__(self, service: DurableJobService) -> None:
        self._service = service
        self._tasks: dict[JobId, asyncio.Task[None]] = {}

    def track(self, job_id: JobId, task: asyncio.Task[None]) -> None:
        if job_id in self._tasks:
            raise ValidationError("durable job is already active in this process")
        self._tasks[job_id] = task

    def untrack(self, job_id: JobId, task: asyncio.Task[None]) -> None:
        if self._tasks.get(job_id) is task:
            del self._tasks[job_id]

    async def cancel(self, job_id: JobId) -> bool:
        task = self._tasks.get(job_id)
        if task is not None:
            return task.cancel()
        await asyncio.to_thread(self._service.cancel, job_id)
        return True


class DurableJobWorker:
    def __init__(
        self,
        service: DurableJobService,
        handlers: Mapping[str, DurableJobHandler],
        *,
        queue: str,
        worker_id: str,
        claim_policy: ClaimPolicy,
        poll_interval_seconds: float = 1.0,
        heartbeat_interval_seconds: float = 10.0,
        recovery_batch_size: int = 100,
        recovery_interval_seconds: float = 30.0,
        controller: DurableJobController | None = None,
        telemetry: JobTelemetry | None = None,
        failure_observer: FailureObserver | None = None,
    ) -> None:
        if not queue.strip() or not worker_id.strip():
            raise ValidationError("worker queue and ID must not be empty")
        if poll_interval_seconds <= 0 or heartbeat_interval_seconds <= 0:
            raise ValidationError("worker intervals must be positive")
        if heartbeat_interval_seconds >= claim_policy.lease_for.total_seconds():
            raise ValidationError("worker heartbeat interval must be below its lease duration")
        if isinstance(recovery_batch_size, bool) or recovery_batch_size <= 0:
            raise ValidationError("worker recovery batch size must be a positive integer")
        if recovery_interval_seconds <= 0:
            raise ValidationError("worker recovery interval must be positive")
        self._service = service
        self._handlers = dict(handlers)
        self._queue = queue.strip()
        self._worker_id = worker_id.strip()
        self._claim_policy = claim_policy
        self._poll_interval_seconds = poll_interval_seconds
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._recovery_batch_size = recovery_batch_size
        self._recovery_interval_seconds = recovery_interval_seconds
        self._tasks: dict[JobId, asyncio.Task[None]] = {}
        self._controller = controller
        self._telemetry = telemetry or NoOpJobTelemetry()
        self._failure_observer = failure_observer

    @property
    def active_count(self) -> int:
        return len(self._tasks)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        next_recovery_at = 0.0
        while True:
            try:
                now = loop.time()
                if now >= next_recovery_at:
                    await asyncio.to_thread(
                        self._service.recover_expired,
                        limit=self._recovery_batch_size,
                    )
                    next_recovery_at = now + self._recovery_interval_seconds
                processed = await self.run_once()
            except TemporaryUnavailableError:
                processed = False
            if not processed:
                await asyncio.sleep(self._poll_interval_seconds)

    async def run_once(self) -> bool:
        lease = await asyncio.to_thread(
            self._service.claim,
            self._queue,
            self._worker_id,
            self._claim_policy,
        )
        if lease is None:
            return False
        task = asyncio.create_task(self._execute(lease))
        self._tasks[lease.job.id] = task
        if self._controller is not None:
            self._controller.track(lease.job.id, task)
        try:
            await task
        finally:
            self._tasks.pop(lease.job.id, None)
            if self._controller is not None:
                self._controller.untrack(lease.job.id, task)
        return True

    async def cancel(self, job_id: JobId) -> bool:
        if self._controller is not None:
            return await self._controller.cancel(job_id)
        task = self._tasks.get(job_id)
        if task is not None:
            return task.cancel()
        await asyncio.to_thread(self._service.cancel, job_id)
        return True

    async def _execute(self, lease: JobLease) -> None:
        with self._telemetry.execution(lease.job) as observation:
            processing = asyncio.create_task(self._invoke(lease.job))
            heartbeat = asyncio.create_task(self._heartbeat(lease))
            try:
                done, _ = await asyncio.wait(
                    (processing, heartbeat),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if heartbeat in done:
                    heartbeat.result()
                await processing
            except asyncio.CancelledError:
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
                await asyncio.to_thread(self._service.cancel, lease.job.id)
                observation.finish("cancelled")
                raise
            except BaseException as error:
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
                disposition = await asyncio.to_thread(self._service.fail, lease, error)
                if disposition is FailureDisposition.FAILED and self._failure_observer is not None:
                    with suppress(Exception):
                        await self._failure_observer(lease.job, error)
                observation.finish("failed")
            else:
                await asyncio.to_thread(self._service.succeed, lease)
                observation.finish("succeeded")
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    async def _invoke(self, job: Job) -> None:
        handler_id = job.payload.get("handler")
        if handler_id is None:
            raise ValidationError("durable job payload has no handler")
        try:
            handler = self._handlers[handler_id]
        except KeyError as error:
            raise ValidationError("durable job handler is not registered") from error
        await handler(job)

    async def _heartbeat(self, lease: JobLease) -> None:
        current = lease
        while True:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            current = await asyncio.to_thread(
                self._service.heartbeat,
                current,
                lease_for=self._claim_policy.lease_for,
            )
