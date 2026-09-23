"""Behavioral tests for the explicitly non-durable in-process executor."""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from diva.application.job_executor import ExecutionStatus, InProcessJobExecutor
from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, ErrorCode, TemporaryUnavailableError, ValidationError
from diva.core.identifiers import JobId


def job_id(suffix: int) -> JobId:
    return JobId(UUID(f"00000000-0000-4000-8000-{suffix:012d}"))


def test_executor_requires_positive_configured_limits() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        InProcessJobExecutor({})
    for value in (0, -1, True):
        with pytest.raises(ValidationError, match="positive integers"):
            InProcessJobExecutor({ResourceClass.CPU_MEDIA: value})


def test_executor_reports_success_and_is_not_durable() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.CPU_MEDIA: 1})
        called = False

        async def handler() -> None:
            nonlocal called
            called = True

        task = executor.submit(job_id(1), ResourceClass.CPU_MEDIA, handler)
        outcome = await task
        await asyncio.sleep(0)

        assert called
        assert outcome.status is ExecutionStatus.SUCCEEDED
        assert outcome.error_code is None
        assert executor.active_count == 0
        assert executor.durable is False

    asyncio.run(scenario())


def test_executor_classifies_expected_and_unexpected_failures() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.EXTERNAL_AI: 2})

        async def expected_failure() -> None:
            raise TemporaryUnavailableError("provider timeout")

        async def unexpected_failure() -> None:
            raise RuntimeError("secret detail must not escape")

        expected, unexpected = await asyncio.gather(
            executor.submit(job_id(1), ResourceClass.EXTERNAL_AI, expected_failure),
            executor.submit(job_id(2), ResourceClass.EXTERNAL_AI, unexpected_failure),
        )

        assert expected.status is ExecutionStatus.FAILED
        assert expected.error_code is ErrorCode.TEMPORARY_UNAVAILABLE
        assert unexpected.status is ExecutionStatus.FAILED
        assert unexpected.error_code is ErrorCode.INTERNAL

    asyncio.run(scenario())


def test_executor_enforces_resource_concurrency() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.CPU_MEDIA: 1})
        release = asyncio.Event()
        first_started = asyncio.Event()
        running = 0
        maximum = 0

        async def handler() -> None:
            nonlocal maximum, running
            running += 1
            maximum = max(maximum, running)
            first_started.set()
            await release.wait()
            running -= 1

        first = executor.submit(job_id(1), ResourceClass.CPU_MEDIA, handler)
        second = executor.submit(job_id(2), ResourceClass.CPU_MEDIA, handler)
        await first_started.wait()
        await asyncio.sleep(0)
        assert running == 1
        release.set()
        await asyncio.gather(first, second)
        assert maximum == 1

    asyncio.run(scenario())


def test_executor_rejects_unconfigured_or_duplicate_job() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.CPU_MEDIA: 1})
        release = asyncio.Event()

        async def handler() -> None:
            await release.wait()

        task = executor.submit(job_id(1), ResourceClass.CPU_MEDIA, handler)
        with pytest.raises(ValidationError, match="no concurrency limit"):
            executor.submit(job_id(2), ResourceClass.NETWORK, handler)
        with pytest.raises(ConflictError, match="already active"):
            executor.submit(job_id(1), ResourceClass.CPU_MEDIA, handler)
        release.set()
        await task

    asyncio.run(scenario())


def test_executor_cancels_active_and_queued_work() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.CPU_MEDIA: 1})
        started = asyncio.Event()

        async def handler() -> None:
            started.set()
            await asyncio.Event().wait()

        active = executor.submit(job_id(1), ResourceClass.CPU_MEDIA, handler)
        queued = executor.submit(job_id(2), ResourceClass.CPU_MEDIA, handler)
        await started.wait()
        assert executor.cancel(job_id(1))
        assert executor.cancel(job_id(2))
        outcomes = await asyncio.gather(active, queued, return_exceptions=True)
        await asyncio.sleep(0)

        assert all(isinstance(outcome, asyncio.CancelledError) for outcome in outcomes)
        assert active.cancelled()
        assert queued.cancelled()
        assert not executor.cancel(job_id(99))
        assert executor.active_count == 0

    asyncio.run(scenario())


def test_shutdown_cancels_all_tasks_and_empty_shutdown_is_safe() -> None:
    async def scenario() -> None:
        executor = InProcessJobExecutor({ResourceClass.NETWORK: 2})

        async def handler() -> None:
            await asyncio.Event().wait()

        tasks = [executor.submit(job_id(index), ResourceClass.NETWORK, handler) for index in (1, 2)]
        await asyncio.sleep(0)
        await executor.shutdown()
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(0)

        assert all(isinstance(outcome, asyncio.CancelledError) for outcome in outcomes)
        assert all(task.cancelled() for task in tasks)
        assert executor.active_count == 0
        await executor.shutdown()

    asyncio.run(scenario())
