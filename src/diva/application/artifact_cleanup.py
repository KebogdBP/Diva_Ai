"""TTL cleanup for persisted artifact metadata and content."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from diva.application.ports.files import ArtifactStore
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class CleanupReport:
    examined: int
    deleted: int


class ArtifactCleanupService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        store: ArtifactStore,
        clock: Clock,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._store = store
        self._clock = clock

    async def delete_expired(self, *, limit: int) -> CleanupReport:
        artifacts = self._expired(limit)
        deleted = 0
        for artifact in artifacts:
            await self._store.delete_artifact(artifact)
            if self._delete_metadata(artifact):
                deleted += 1
        return CleanupReport(examined=len(artifacts), deleted=deleted)

    def _expired(self, limit: int) -> tuple[Artifact, ...]:
        with self._unit_of_work_factory() as unit_of_work:
            return tuple(unit_of_work.artifacts.list_expired(at=self._clock.now(), limit=limit))

    def _delete_metadata(self, artifact: Artifact) -> bool:
        with self._unit_of_work_factory() as unit_of_work:
            deleted = unit_of_work.artifacts.delete(artifact.id, artifact.owner_user_id)
            unit_of_work.commit()
        return deleted


class ArtifactCleanupWorker:
    def __init__(
        self,
        service: ArtifactCleanupService,
        *,
        interval_seconds: float,
        batch_size: int,
    ) -> None:
        if interval_seconds <= 0 or batch_size <= 0:
            raise ValueError("cleanup interval and batch size must be positive")
        self._service = service
        self._interval_seconds = interval_seconds
        self._batch_size = batch_size

    async def run(self) -> None:
        while True:
            await self._service.delete_expired(limit=self._batch_size)
            await asyncio.sleep(self._interval_seconds)
