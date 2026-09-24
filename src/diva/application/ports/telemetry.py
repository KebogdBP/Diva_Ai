"""Provider-neutral telemetry boundary for durable execution."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Protocol

from diva.core.jobs import Job


class JobExecutionObservation(Protocol):
    def finish(self, outcome: str) -> None: ...


class JobTelemetry(Protocol):
    def execution(self, job: Job) -> AbstractContextManager[JobExecutionObservation]: ...


class _NoOpObservation:
    def finish(self, outcome: str) -> None:
        del outcome


class NoOpJobTelemetry:
    @contextmanager
    def execution(self, job: Job) -> Iterator[JobExecutionObservation]:
        del job
        yield _NoOpObservation()
