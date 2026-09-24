"""Throttled persistence of normalized operation progress."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from diva.application.ports.transactions import UnitOfWork
from diva.core.errors import ValidationError
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, OperationId, UuidFactory
from diva.core.media import MediaProgress, ProgressUnit
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class ProgressPolicy:
    minimum_interval: timedelta = timedelta(seconds=1)
    minimum_fraction_delta: float = 0.05

    def __post_init__(self) -> None:
        if self.minimum_interval < timedelta(0):
            raise ValidationError("progress interval must not be negative")
        if not 0 < self.minimum_fraction_delta <= 1:
            raise ValidationError("progress fraction delta must be within (0, 1]")


class OperationProgressRecorder:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        operation_id: OperationId,
        clock: Clock,
        uuid_factory: UuidFactory,
        policy: ProgressPolicy = ProgressPolicy(),
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._operation_id = operation_id
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._policy = policy
        self._last_fraction: float | None = None
        self._last_unit: ProgressUnit | None = None
        self._last_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def report(self, progress: MediaProgress) -> None:
        async with self._lock:
            now = self._clock.now()
            if not self._should_persist(progress, now):
                return
            event = OperationEvent(
                EventId.new(self._uuid_factory),
                self._operation_id,
                "operation.progress",
                now,
                {
                    "completed": progress.completed,
                    "total": progress.total,
                    "fraction": progress.fraction,
                    "unit": progress.unit.value,
                },
            )
            await asyncio.to_thread(self._persist, event)
            self._last_fraction = progress.fraction
            self._last_unit = progress.unit
            self._last_at = now

    def _should_persist(self, progress: MediaProgress, now: datetime) -> bool:
        if self._last_fraction is None or self._last_at is None:
            return True
        if progress.unit is not self._last_unit:
            return True
        if progress.fraction < self._last_fraction:
            return False
        if progress.fraction >= 1:
            return self._last_fraction < 1
        if now - self._last_at < self._policy.minimum_interval:
            return False
        return progress.fraction - self._last_fraction >= self._policy.minimum_fraction_delta

    def _persist(self, event: OperationEvent) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operation_events.append(event)
            unit_of_work.commit()
