"""Idempotent operation lifecycle around file intake."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import ContentSource
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact
from diva.core.errors import ConflictError
from diva.core.identifiers import OperationId, UserId, UuidFactory
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class FileIntakeResult:
    operation_id: OperationId
    artifact: Artifact
    duplicate: bool


class FileIntakeWorkflow:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        intake: FileIntakeService,
        clock: Clock,
        uuid_factory: UuidFactory,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._intake = intake
        self._clock = clock
        self._uuid_factory = uuid_factory

    async def execute(
        self,
        source: ContentSource,
        *,
        owner_user_id: UserId,
        idempotency_key: str,
        policy: IntakePolicy,
    ) -> FileIntakeResult:
        operation, created = await asyncio.to_thread(
            self._get_or_create_operation,
            owner_user_id,
            idempotency_key,
        )
        if not created:
            artifact = await asyncio.to_thread(self._existing_artifact, operation)
            if artifact is None:
                raise ConflictError("file intake update is already being processed")
            return FileIntakeResult(operation.id, artifact, duplicate=True)

        running = await asyncio.to_thread(self._mark_running, operation)
        try:
            artifact = await self._intake.ingest(
                source,
                operation_id=running.id,
                owner_user_id=owner_user_id,
                policy=policy,
            )
        except asyncio.CancelledError:
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.CANCELLED)
            raise
        except BaseException:
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.FAILED)
            raise
        try:
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.SUCCEEDED)
        except BaseException:
            await self._intake.discard(artifact)
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.FAILED)
            raise
        return FileIntakeResult(running.id, artifact, duplicate=False)

    def _get_or_create_operation(
        self,
        owner_user_id: UserId,
        idempotency_key: str,
    ) -> tuple[Operation, bool]:
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id="file.intake",
            idempotency_key=idempotency_key,
            now=self._clock.now(),
        )
        with self._unit_of_work_factory() as unit_of_work:
            persisted, created = unit_of_work.operations.get_or_add(operation)
            unit_of_work.commit()
        return persisted, created

    def _existing_artifact(self, operation: Operation) -> Artifact | None:
        if operation.status is not OperationStatus.SUCCEEDED:
            return None
        with self._unit_of_work_factory() as unit_of_work:
            artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
        return artifacts[0] if artifacts else None

    def _mark_running(self, operation: Operation) -> Operation:
        now = self._clock.now()
        queued = operation.transition_to(OperationStatus.QUEUED, at=now)
        running = queued.transition_to(OperationStatus.RUNNING, at=now)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(running, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return running

    def _mark_terminal(self, operation: Operation, status: OperationStatus) -> None:
        terminal = operation.transition_to(status, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            current = unit_of_work.operations.get(operation.id)
            if current is None or current.status.is_terminal:
                return
            terminal = current.transition_to(status, at=self._clock.now())
            unit_of_work.operations.save(terminal, expected_updated_at=current.updated_at)
            unit_of_work.commit()
