"""Idempotent processing-to-delivery lifecycle shared by media modules."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import (
    ArtifactDelivery,
    ContentSource,
    DeliveryReceipt,
    DeliveryTarget,
)
from diva.application.ports.resources import ResourceLimiter
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import ConflictError
from diva.core.identifiers import OperationId, UserId, UuidFactory
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]
type MediaSourceFactory = Callable[[], Awaitable[ContentSource]]


@dataclass(frozen=True, slots=True)
class MediaWorkflowResult:
    operation_id: OperationId
    artifact: Artifact
    delivery: DeliveryReceipt | None
    duplicate: bool


class MediaWorkflow:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        limiter: ResourceLimiter,
        capabilities: CapabilityRegistry,
        clock: Clock,
        uuid_factory: UuidFactory,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._intake = intake
        self._delivery = delivery
        self._limiter = limiter
        self._capabilities = capabilities
        self._clock = clock
        self._uuid_factory = uuid_factory

    async def execute(
        self,
        source_factory: MediaSourceFactory,
        *,
        owner_user_id: UserId,
        idempotency_key: str,
        capability_id: str,
        target: DeliveryTarget,
        policy: IntakePolicy,
    ) -> MediaWorkflowResult:
        capability = self._capabilities.get(capability_id)
        operation, created = await asyncio.to_thread(
            self._get_or_create,
            owner_user_id,
            idempotency_key,
            capability_id,
        )
        if not created:
            artifact = await asyncio.to_thread(self._existing_artifact, operation)
            if artifact is None:
                raise ConflictError("media operation is already being processed")
            return MediaWorkflowResult(operation.id, artifact, None, True)

        running = await asyncio.to_thread(self._mark_running, operation)
        result_artifact: Artifact | None = None
        try:
            async with self._limiter.acquire(capability.resource_class):
                source = await source_factory()
                result_artifact = await self._intake.ingest(
                    source,
                    operation_id=running.id,
                    owner_user_id=owner_user_id,
                    policy=policy,
                    role=ArtifactRole.RESULT,
                )
            delivering = await asyncio.to_thread(
                self._transition,
                running,
                OperationStatus.DELIVERING,
            )
            receipt = await self._delivery.deliver(result_artifact, target)
            await asyncio.to_thread(self._transition, delivering, OperationStatus.SUCCEEDED)
        except asyncio.CancelledError:
            if result_artifact is not None:
                await self._intake.discard(result_artifact)
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.CANCELLED)
            raise
        except BaseException:
            if result_artifact is not None:
                await self._intake.discard(result_artifact)
            await asyncio.to_thread(self._mark_terminal, running, OperationStatus.FAILED)
            raise
        return MediaWorkflowResult(running.id, result_artifact, receipt, False)

    def _get_or_create(
        self,
        owner_user_id: UserId,
        idempotency_key: str,
        capability_id: str,
    ) -> tuple[Operation, bool]:
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id=capability_id,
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
        queued = self._transition(operation, OperationStatus.QUEUED)
        return self._transition(queued, OperationStatus.RUNNING)

    def _transition(self, operation: Operation, status: OperationStatus) -> Operation:
        updated = operation.transition_to(status, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated

    def _mark_terminal(self, operation: Operation, status: OperationStatus) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            current = unit_of_work.operations.get(operation.id)
            if current is None or current.status.is_terminal:
                return
            terminal = current.transition_to(status, at=self._clock.now())
            unit_of_work.operations.save(terminal, expected_updated_at=current.updated_at)
            unit_of_work.commit()
