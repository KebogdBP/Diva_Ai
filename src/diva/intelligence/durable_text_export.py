"""Durable, non-AI conversion of saved text and transcripts."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum

from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import (
    ArtifactDelivery,
    ArtifactStore,
    DeliveryTarget,
    IncomingContent,
)
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import (
    CapabilityDisabledError,
    ConflictError,
    ForbiddenError,
    LimitExceededError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, JobId, OperationId, TranscriptId, UserId, UuidFactory
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock
from diva.core.transcripts import Transcript
from diva.intelligence.text_exports import TextDocumentExporter, TextExport, TextExportFormat

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class TextExportSubject(StrEnum):
    TRANSCRIPT = "t"
    ARTIFACT = "a"


@dataclass(frozen=True, slots=True)
class TextExportActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool


class TextExportGateway:
    def __init__(self, service: DurableTextExportService) -> None:
        self._service = service

    async def execute(
        self,
        subject: TextExportSubject,
        subject_id: TranscriptId | ArtifactId,
        output: TextExportFormat,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> TextExportActionResult:
        return await self._service.enqueue(
            subject,
            subject_id,
            output,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )


class DurableTextExportService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        store: ArtifactStore,
        exporter: TextDocumentExporter,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        capabilities: CapabilityRegistry,
        result_policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        max_text_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._store = store
        self._exporter = exporter
        self._intake = intake
        self._delivery = delivery
        self._capabilities = capabilities
        self._result_policy = result_policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._max_text_bytes = max_text_bytes

    async def enqueue(
        self,
        subject: TextExportSubject,
        subject_id: TranscriptId | ArtifactId,
        output: TextExportFormat,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> TextExportActionResult:
        self._validate_subject(subject, subject_id, owner_user_id)
        if chat_id == 0:
            raise ValidationError("text export delivery chat ID must not be zero")
        capability = self._capabilities.get("text.export")
        if not capability.enabled:
            raise CapabilityDisabledError("text export is disabled")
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
                "handler": "text_export",
                "subject": subject.value,
                "subject_id": str(subject_id),
                "output": output.value,
                "owner_user_id": str(owner_user_id),
                "chat_id": str(chat_id),
            },
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, job)
        return TextExportActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    async def handle(self, job: Job) -> None:
        subject, raw_id, output, owner_user_id, chat_id = _payload(job)
        operation = self._operation(job.operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("text export job belongs to another user")
        if operation.status is OperationStatus.SUCCEEDED:
            return
        result_artifact = self._result_artifact(operation.id, owner_user_id)
        if operation.status is OperationStatus.RUNNING and result_artifact is None:
            exported = await self._render(subject, raw_id, output, owner_user_id)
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
            raise ConflictError("text export operation cannot be delivered")
        await self._delivery.deliver(result_artifact, DeliveryTarget(chat_id))
        self._transition(operation, OperationStatus.SUCCEEDED)

    async def _render(
        self,
        subject: TextExportSubject,
        raw_id: str,
        output: TextExportFormat,
        owner_user_id: UserId,
    ) -> TextExport:
        if subject is TextExportSubject.TRANSCRIPT:
            transcript = self._transcript(TranscriptId.parse(raw_id), owner_user_id)
            text = _transcript_text(transcript)
            return self._exporter.render(
                text,
                output,
                title="Субтитры и транскрипт",
                stem="subtitles",
            )
        artifact = self._artifact(ArtifactId.parse(raw_id), owner_user_id)
        text = await self._read_text(artifact)
        return self._exporter.render(text, output, title="Комментарии", stem="comments-ru")

    async def _read_text(self, artifact: Artifact) -> str:
        if artifact.mime_type != "text/plain":
            raise UnsupportedInputError("text export requires a plain-text artifact")
        content = bytearray()
        async for chunk in self._store.read_chunks(artifact):
            content.extend(chunk)
            if len(content) > self._max_text_bytes:
                raise LimitExceededError("text export input exceeds its byte limit")
        try:
            return bytes(content).decode("utf-8")
        except UnicodeDecodeError as error:
            raise UnsupportedInputError("text export input is not valid UTF-8") from error

    def _validate_subject(
        self,
        subject: TextExportSubject,
        subject_id: TranscriptId | ArtifactId,
        owner_user_id: UserId,
    ) -> None:
        if subject is TextExportSubject.TRANSCRIPT:
            if not isinstance(subject_id, TranscriptId):
                raise ValidationError("transcript export requires a transcript ID")
            self._transcript(subject_id, owner_user_id)
            return
        if not isinstance(subject_id, ArtifactId):
            raise ValidationError("artifact export requires an artifact ID")
        self._artifact(subject_id, owner_user_id)

    def _transcript(self, transcript_id: TranscriptId, owner_user_id: UserId) -> Transcript:
        with self._unit_of_work_factory() as unit_of_work:
            transcript = unit_of_work.transcripts.get(transcript_id)
        if transcript is None:
            raise NotFoundError("transcript does not exist")
        if transcript.owner_user_id != owner_user_id:
            raise ForbiddenError("transcript belongs to another user")
        return transcript

    def _artifact(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("text artifact does not exist or has expired")
        if artifact.mime_type != "text/plain":
            raise UnsupportedInputError("text export requires a plain-text artifact")
        return artifact

    def _operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("text export operation does not exist")
        return operation

    def _result_artifact(self, operation_id: OperationId, owner_user_id: UserId) -> Artifact | None:
        with self._unit_of_work_factory() as unit_of_work:
            artifacts = unit_of_work.artifacts.list_for_operation(operation_id)
        if not artifacts:
            return None
        if len(artifacts) != 1 or artifacts[0].owner_user_id != owner_user_id:
            raise ConflictError("text export operation has invalid result artifacts")
        return artifacts[0]

    def _transition(self, operation: Operation, target: OperationStatus) -> Operation:
        updated = operation.transition_to(target, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated


class _ExportContentSource:
    def __init__(self, exported: TextExport) -> None:
        self._exported = exported

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._exported.content

        declared_mime = (
            "application/zip"
            if self._exported.mime_type
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            else self._exported.mime_type
        )
        yield IncomingContent(
            self._exported.filename,
            declared_mime,
            len(self._exported.content),
            chunks(),
        )


def _transcript_text(transcript: Transcript) -> str:
    lines: list[str] = []
    for segment in transcript.segments:
        total_seconds = segment.start_ms // 1_000
        hours, remainder = divmod(total_seconds, 3_600)
        minutes, seconds = divmod(remainder, 60)
        timestamp = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        speaker = f" · {segment.speaker}" if segment.speaker else ""
        lines.append(f"[{timestamp}{speaker}] {segment.text}")
    return "\n".join(lines)


def _payload(job: Job) -> tuple[TextExportSubject, str, TextExportFormat, UserId, int]:
    try:
        subject = TextExportSubject(job.payload["subject"])
        raw_id = job.payload["subject_id"]
        output = TextExportFormat(job.payload["output"])
        owner_user_id = UserId(int(job.payload["owner_user_id"]))
        chat_id = int(job.payload["chat_id"])
        if subject is TextExportSubject.TRANSCRIPT:
            TranscriptId.parse(raw_id)
        else:
            ArtifactId.parse(raw_id)
    except (KeyError, TypeError, ValueError) as error:
        raise ValidationError("durable text export payload is invalid") from error
    if chat_id == 0:
        raise ValidationError("durable text export payload is invalid")
    return subject, raw_id, output, owner_user_id, chat_id
