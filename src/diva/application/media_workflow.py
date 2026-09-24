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
from diva.application.ports.media import ProgressCallback
from diva.application.ports.resources import ResourceLimiter
from diva.application.ports.transactions import UnitOfWork
from diva.application.progress import OperationProgressRecorder, ProgressPolicy
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import ConflictError
from diva.core.identifiers import OperationId, UserId, UuidFactory
from diva.core.media import MediaProgress
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]
type MediaSourceFactory = Callable[[ProgressCallback], Awaitable[ContentSource]]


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
        progress_policy: ProgressPolicy = ProgressPolicy(),
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._intake = intake
        self._delivery = delivery
        self._limiter = limiter
        self._capabilities = capabilities
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._progress_policy = progress_policy

    async def execute(
        self,
        source_factory: MediaSourceFactory,
        *,
        owner_user_id: UserId,
        idempotency_key: str,
        capability_id: str,
        target: DeliveryTarget,
        policy: IntakePolicy,
        progress_callback: ProgressCallback | None = None,
    ) -> MediaWorkflowResult:
        self._capabilities.get(capability_id)
        operation, created = await asyncio.to_thread(
            self._get_or_create,
            owner_user_id,
            idempotency_key,
            capability_id,
        )
        if not created:
            if operation.status is not OperationStatus.SUCCEEDED:
                raise ConflictError("media operation is already being processed")
            artifact = await asyncio.to_thread(self._existing_artifact, operation)
            if artifact is None:
                raise ConflictError("media operation is already being processed")
            return MediaWorkflowResult(operation.id, artifact, None, True)

        running = await asyncio.to_thread(self._mark_running, operation)
        return await self._execute_running(
            running,
            source_factory,
            owner_user_id=owner_user_id,
            target=target,
            policy=policy,
            progress_callback=progress_callback,
        )

    async def execute_existing(
        self,
        source_factory: MediaSourceFactory,
        *,
        operation_id: OperationId,
        owner_user_id: UserId,
        target: DeliveryTarget,
        policy: IntakePolicy,
        progress_callback: ProgressCallback | None = None,
        defer_failure_terminal: bool = False,
    ) -> MediaWorkflowResult:
        operation = await asyncio.to_thread(self._existing_operation, operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ConflictError("media operation belongs to another user")
        self._capabilities.get(operation.capability_id)
        if operation.status is OperationStatus.SUCCEEDED:
            artifact = await asyncio.to_thread(self._existing_artifact, operation)
            if artifact is None:
                raise ConflictError("successful media operation has no result")
            return MediaWorkflowResult(operation.id, artifact, None, True)
        if operation.status is OperationStatus.DELIVERING:
            artifact = await asyncio.to_thread(self._existing_artifact, operation)
            if artifact is None:
                raise ConflictError("delivering media operation has no result")
            try:
                receipt = await self._delivery.deliver(artifact, target)
                await asyncio.to_thread(
                    self._transition,
                    operation,
                    OperationStatus.SUCCEEDED,
                )
            except asyncio.CancelledError:
                await self._intake.discard(artifact)
                if not defer_failure_terminal:
                    await asyncio.to_thread(
                        self._mark_terminal,
                        operation,
                        OperationStatus.CANCELLED,
                    )
                raise
            except BaseException:
                if not defer_failure_terminal:
                    await self._intake.discard(artifact)
                    await asyncio.to_thread(
                        self._mark_terminal,
                        operation,
                        OperationStatus.FAILED,
                    )
                raise
            return MediaWorkflowResult(operation.id, artifact, receipt, False)
        if operation.status is not OperationStatus.RUNNING:
            raise ConflictError("media operation is not claimed for execution")
        return await self._execute_running(
            operation,
            source_factory,
            owner_user_id=owner_user_id,
            target=target,
            policy=policy,
            progress_callback=progress_callback,
            defer_failure_terminal=defer_failure_terminal,
        )

    async def _execute_running(
        self,
        running: Operation,
        source_factory: MediaSourceFactory,
        *,
        owner_user_id: UserId,
        target: DeliveryTarget,
        policy: IntakePolicy,
        progress_callback: ProgressCallback | None,
        defer_failure_terminal: bool = False,
    ) -> MediaWorkflowResult:
        capability = self._capabilities.get(running.capability_id)
        progress = OperationProgressRecorder(
            self._unit_of_work_factory,
            running.id,
            self._clock,
            self._uuid_factory,
            self._progress_policy,
        )

        async def report(value: MediaProgress) -> None:
            await progress.report(value)
            if progress_callback is not None:
                try:
                    await progress_callback(value)
                except Exception:
                    # Delivery of a best-effort UI update must not abort media processing.
                    return

        result_artifact: Artifact | None = None
        delivering: Operation | None = None
        try:
            async with self._limiter.acquire(capability.resource_class):
                source = await source_factory(report)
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
            if not defer_failure_terminal:
                await asyncio.to_thread(self._mark_terminal, running, OperationStatus.CANCELLED)
            raise
        except BaseException:
            if result_artifact is not None and (delivering is None or not defer_failure_terminal):
                await self._intake.discard(result_artifact)
            if not defer_failure_terminal:
                await asyncio.to_thread(self._mark_terminal, running, OperationStatus.FAILED)
            raise
        return MediaWorkflowResult(running.id, result_artifact, receipt, False)

    def _existing_operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise ConflictError("media operation does not exist")
        return operation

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
        if operation.status not in {OperationStatus.DELIVERING, OperationStatus.SUCCEEDED}:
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
