"""Durable transcription, export and delivery orchestration."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import ArtifactDelivery, DeliveryTarget, IncomingContent
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import (
    CapabilityDisabledError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import (
    ArtifactId,
    JobId,
    OperationId,
    TranscriptId,
    UserId,
    UuidFactory,
)
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock
from diva.intelligence.contracts import TranscriptionRequest
from diva.intelligence.exports import TranscriptExport, TranscriptExporter, TranscriptExportFormat
from diva.intelligence.transcription import TranscriptionService

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class TranscriptionActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool


class TranscriptionGateway(Protocol):
    def available(self, artifact: Artifact) -> bool: ...

    async def execute(
        self,
        artifact_id: ArtifactId,
        output: TranscriptExportFormat,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> TranscriptionActionResult: ...


class TranscriptReadyNotifier(Protocol):
    async def notify(self, chat_id: int, transcript_id: TranscriptId) -> None: ...


class DurableTranscriptionService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        transcription: TranscriptionService,
        exporter: TranscriptExporter,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        capabilities: CapabilityRegistry,
        result_policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        model: str,
        ready_notifier: TranscriptReadyNotifier | None = None,
    ) -> None:
        if not model.strip():
            raise ValidationError("transcription model must not be empty")
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._transcription = transcription
        self._exporter = exporter
        self._intake = intake
        self._delivery = delivery
        self._capabilities = capabilities
        self._result_policy = result_policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._model = model.strip()
        self._ready_notifier = ready_notifier

    def available(self, artifact: Artifact) -> bool:
        capability = self._capabilities.get("transcript.create")
        return capability.enabled and artifact.kind in capability.input_kinds

    async def enqueue(
        self,
        artifact_id: ArtifactId,
        output: TranscriptExportFormat,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> TranscriptionActionResult:
        artifact = self._artifact(artifact_id, owner_user_id)
        if not self.available(artifact):
            raise CapabilityDisabledError("transcription capability is disabled")
        if chat_id == 0:
            raise ValidationError("delivery chat ID must not be zero")
        capability = self._capabilities.get("transcript.create")
        now = self._clock.now()
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id=capability.id,
            idempotency_key=idempotency_key,
            now=now,
        )
        job = Job.create(
            job_id=JobId.new(self._uuid_factory),
            operation_id=operation.id,
            resource_class=capability.resource_class,
            queue=capability.queue,
            max_attempts=3,
            payload={
                "handler": "transcription",
                "artifact_id": str(artifact.id),
                "owner_user_id": str(owner_user_id),
                "chat_id": str(chat_id),
                "output": output.value,
                "model": self._model,
            },
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, job)
        return TranscriptionActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    async def handle(self, job: Job) -> None:
        artifact_id, owner_user_id, chat_id, output, model = _payload(job)
        operation = self._operation(job.operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("transcription job belongs to another user")
        if operation.status is OperationStatus.SUCCEEDED:
            return
        result_artifact = self._result_artifact(operation.id, owner_user_id)
        if operation.status is OperationStatus.RUNNING and result_artifact is None:
            transcript = await self._transcription.create(
                artifact_id,
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                request=TranscriptionRequest(model),
            )
            exported = self._exporter.render(transcript.transcript, output)
            result_artifact = await self._intake.ingest(
                _ExportContentSource(exported),
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                policy=self._result_policy,
                role=ArtifactRole.RESULT,
            )
        if operation.status is OperationStatus.RUNNING:
            operation = self._transition(operation, OperationStatus.DELIVERING)
        if operation.status is not OperationStatus.DELIVERING or result_artifact is None:
            raise ConflictError("transcription operation cannot be delivered")
        await self._delivery.deliver(result_artifact, DeliveryTarget(chat_id))
        if self._ready_notifier is not None:
            transcript_id = self._transcript_id(artifact_id, operation.id, owner_user_id)
            await self._ready_notifier.notify(chat_id, transcript_id)
        self._transition(operation, OperationStatus.SUCCEEDED)

    def _transcript_id(
        self,
        artifact_id: ArtifactId,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> TranscriptId:
        with self._unit_of_work_factory() as unit_of_work:
            transcripts = tuple(
                transcript
                for transcript in unit_of_work.transcripts.list_for_input(artifact_id)
                if transcript.operation_id == operation_id
            )
        if len(transcripts) != 1 or transcripts[0].owner_user_id != owner_user_id:
            raise ConflictError("transcription operation has invalid transcript")
        return transcripts[0].id

    def _artifact(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("transcription input does not exist or has expired")
        if artifact.kind not in {ArtifactKind.AUDIO, ArtifactKind.VIDEO}:
            raise UnsupportedInputError("transcription requires audio or video")
        return artifact

    def _operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("transcription operation does not exist")
        return operation

    def _result_artifact(
        self,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> Artifact | None:
        with self._unit_of_work_factory() as unit_of_work:
            artifacts = unit_of_work.artifacts.list_for_operation(operation_id)
        if not artifacts:
            return None
        if len(artifacts) != 1 or artifacts[0].owner_user_id != owner_user_id:
            raise ConflictError("transcription operation has invalid result artifacts")
        return artifacts[0]

    def _transition(self, operation: Operation, target: OperationStatus) -> Operation:
        updated = operation.transition_to(target, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated


class QueuedTranscriptions:
    def __init__(self, service: DurableTranscriptionService) -> None:
        self._service = service

    def available(self, artifact: Artifact) -> bool:
        return self._service.available(artifact)

    async def execute(
        self,
        artifact_id: ArtifactId,
        output: TranscriptExportFormat,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> TranscriptionActionResult:
        return await self._service.enqueue(
            artifact_id,
            output,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )


class _ExportContentSource:
    def __init__(self, exported: TranscriptExport) -> None:
        self._exported = exported

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._exported.content

        mime_type = (
            "application/zip"
            if self._exported.mime_type
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            else self._exported.mime_type
        )
        yield IncomingContent(
            self._exported.filename,
            mime_type,
            len(self._exported.content),
            chunks(),
        )


def _payload(
    job: Job,
) -> tuple[ArtifactId, UserId, int, TranscriptExportFormat, str]:
    try:
        artifact_id = ArtifactId.parse(job.payload["artifact_id"])
        owner_user_id = UserId(int(job.payload["owner_user_id"]))
        chat_id = int(job.payload["chat_id"])
        output = TranscriptExportFormat(job.payload["output"])
        model = job.payload["model"].strip()
    except (KeyError, TypeError, ValueError) as error:
        raise ValidationError("durable transcription payload is invalid") from error
    if chat_id == 0 or not model:
        raise ValidationError("durable transcription payload is invalid")
    return artifact_id, owner_user_id, chat_id, output, model
