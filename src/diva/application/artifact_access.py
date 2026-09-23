"""Read-side access checks for artifact delivery adapters."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact
from diva.core.errors import NotFoundError
from diva.core.identifiers import ArtifactId, UserId
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class ArtifactAccessService:
    def __init__(self, unit_of_work_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock

    async def get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        artifact = await asyncio.to_thread(self._get_for_owner, artifact_id, owner_user_id)
        return self._require_active(artifact)

    async def get_for_signed_link(self, artifact_id: ArtifactId) -> Artifact:
        artifact = await asyncio.to_thread(self._get, artifact_id)
        return self._require_active(artifact)

    def _get_for_owner(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact | None:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)

    def _get(self, artifact_id: ArtifactId) -> Artifact | None:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.artifacts.get(artifact_id)

    def _require_active(self, artifact: Artifact | None) -> Artifact:
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("artifact does not exist or has expired")
        return artifact
