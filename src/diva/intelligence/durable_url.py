"""Durable subtitle-first transcript and comments workflows for media URLs."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.ports.files import (
    ArtifactDelivery,
    ContentSource,
    DeliveryTarget,
    IncomingContent,
)
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, RetryPolicy
from diva.core.errors import (
    CapabilityDisabledError,
    ConflictError,
    DivaError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, JobId, OperationId, TranscriptId, UserId, UuidFactory
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock
from diva.core.transcripts import Transcript
from diva.intelligence.contracts import TranscriptionRequest
from diva.intelligence.exports import TranscriptExport, TranscriptExporter, TranscriptExportFormat
from diva.intelligence.transcription import TranscriptionService
from diva.intelligence.url_content import CommentTranslator, PlatformContentProvider

logger = logging.getLogger(__name__)

type UnitOfWorkFactory = Callable[[], UnitOfWork]
type AudioSourceFactory = Callable[[str], ContentSource]


class UrlContentAction(StrEnum):
    TRANSCRIPT = "transcript"
    COMMENTS = "comments"


@dataclass(frozen=True, slots=True)
class UrlContentActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool


class UrlContentGateway(Protocol):
    async def execute(
        self,
        action: UrlContentAction,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> UrlContentActionResult: ...


class UrlContentReadyNotifier(Protocol):
    async def transcript_ready(self, chat_id: int, transcript_id: TranscriptId) -> None: ...

    async def comments_ready(
        self,
        chat_id: int,
        artifact_id: ArtifactId,
        *,
        translated: bool,
    ) -> None: ...


class DurableUrlContentService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        platform: PlatformContentProvider,
        file_workflow: FileIntakeWorkflow,
        input_policy: IntakePolicy,
        audio_source: AudioSourceFactory,
        transcription: TranscriptionService | None,
        exporter: TranscriptExporter,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        capabilities: CapabilityRegistry,
        result_policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        model: str,
        preferred_languages: tuple[str, ...] = ("ru", "en"),
        comments_translator: CommentTranslator | None = None,
        ready_notifier: UrlContentReadyNotifier | None = None,
    ) -> None:
        if transcription is not None and not model.strip():
            raise ValidationError("URL transcription model must not be empty")
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._platform = platform
        self._file_workflow = file_workflow
        self._input_policy = input_policy
        self._audio_source = audio_source
        self._transcription = transcription
        self._exporter = exporter
        self._intake = intake
        self._delivery = delivery
        self._capabilities = capabilities
        self._result_policy = result_policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._model = model.strip()
        self._preferred_languages = preferred_languages
        self._comments_translator = comments_translator
        self._ready_notifier = ready_notifier

    async def enqueue(
        self,
        action: UrlContentAction,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> UrlContentActionResult:
        if chat_id == 0:
            raise ValidationError("delivery chat ID must not be zero")
        capability = self._capabilities.get(f"source.{action.value}")
        if not capability.enabled:
            raise CapabilityDisabledError("URL content capability is disabled")
        now = self._clock.now()
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id=capability.id,
            idempotency_key=idempotency_key,
            now=now,
        )
        max_attempts = 1
        if capability.retry_policy is RetryPolicy.TRANSIENT:
            max_attempts = 5 if action is UrlContentAction.COMMENTS else 3
        job = Job.create(
            job_id=JobId.new(self._uuid_factory),
            operation_id=operation.id,
            resource_class=capability.resource_class,
            queue=capability.queue,
            max_attempts=max_attempts,
            payload={
                "handler": "url_content",
                "action": action.value,
                "url": url,
                "owner_user_id": str(owner_user_id),
                "chat_id": str(chat_id),
            },
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, job)
        return UrlContentActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    async def handle(self, job: Job) -> None:
        action, url, owner_user_id, chat_id = _payload(job)
        operation = self._operation(job.operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("URL content job belongs to another user")
        if operation.status is OperationStatus.SUCCEEDED:
            return
        result_artifact = self._result_artifact(operation.id, owner_user_id)
        if operation.status is OperationStatus.RUNNING and result_artifact is None:
            if action is UrlContentAction.TRANSCRIPT:
                exported = await self._transcript(url, operation, owner_user_id)
            else:
                comments = await self._platform.fetch_comments(url)
                if self._comments_translator is not None:
                    try:
                        comments = await self._comments_translator.translate(comments)
                    except DivaError as error:
                        logger.warning(
                            "Comment translation failed; delivering the original export",
                            extra={"error_code": error.code.value},
                        )
                exported = TranscriptExport(comments.filename, "text/plain", comments.content)
            result_artifact = await self._intake.ingest(
                _BytesContentSource(exported.filename, exported.mime_type, exported.content),
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                policy=self._result_policy,
                role=ArtifactRole.RESULT,
            )
        if operation.status is OperationStatus.RUNNING:
            operation = self._transition(operation, OperationStatus.DELIVERING)
        if operation.status is not OperationStatus.DELIVERING or result_artifact is None:
            raise ConflictError("URL content operation cannot be delivered")
        await self._delivery.deliver(result_artifact, DeliveryTarget(chat_id))
        if self._ready_notifier is not None:
            if action is UrlContentAction.TRANSCRIPT:
                transcript = self._transcript_for_operation(operation.id, owner_user_id)
                await self._ready_notifier.transcript_ready(chat_id, transcript.id)
            else:
                await self._ready_notifier.comments_ready(
                    chat_id,
                    result_artifact.id,
                    translated=result_artifact.filename == "comments-ru.txt",
                )
        self._transition(operation, OperationStatus.SUCCEEDED)

    async def _transcript(
        self,
        url: str,
        operation: Operation,
        owner_user_id: UserId,
    ) -> TranscriptExport:
        if self._transcription is None:
            raise CapabilityDisabledError("URL transcription is disabled")
        subtitle = await self._platform.find_subtitles(
            url,
            preferred_languages=self._preferred_languages,
        )
        source: ContentSource
        if subtitle is not None:
            source = _BytesContentSource(subtitle.filename, "text/plain", subtitle.content)
            source_kind = "subtitles"
        else:
            source = self._audio_source(url)
            source_kind = "audio"
        stored = await self._file_workflow.execute(
            source,
            owner_user_id=owner_user_id,
            idempotency_key=f"url-content:{operation.id}:{source_kind}",
            policy=self._input_policy,
        )
        if subtitle is not None:
            created = await self._transcription.create_from_subtitles(
                stored.artifact.id,
                subtitle.chunk,
                source_id=subtitle.source_id,
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                preferred_languages=self._preferred_languages,
            )
        else:
            created = await self._transcription.create(
                stored.artifact.id,
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                request=TranscriptionRequest(self._model),
                preferred_languages=self._preferred_languages,
            )
        return self._exporter.render(created.transcript, TranscriptExportFormat.TXT)

    def _operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("URL content operation does not exist")
        return operation

    def _transcript_for_operation(
        self,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> Transcript:
        with self._unit_of_work_factory() as unit_of_work:
            transcript = unit_of_work.transcripts.get_for_operation(operation_id)
        if transcript is None or transcript.owner_user_id != owner_user_id:
            raise ConflictError("URL content operation has no owned transcript")
        return transcript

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
            raise ConflictError("URL content operation has invalid result artifacts")
        return artifacts[0]

    def _transition(self, operation: Operation, target: OperationStatus) -> Operation:
        updated = operation.transition_to(target, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated


class QueuedUrlContent:
    def __init__(self, service: DurableUrlContentService) -> None:
        self._service = service

    async def execute(
        self,
        action: UrlContentAction,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> UrlContentActionResult:
        return await self._service.enqueue(
            action,
            url,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )


class _BytesContentSource:
    def __init__(self, filename: str, mime_type: str, content: bytes) -> None:
        self._filename = filename
        self._mime_type = mime_type
        self._content = content

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._content

        yield IncomingContent(
            self._filename,
            self._mime_type,
            len(self._content),
            chunks(),
        )


def _payload(job: Job) -> tuple[UrlContentAction, str, UserId, int]:
    try:
        action = UrlContentAction(job.payload["action"])
        url = job.payload["url"].strip()
        owner_user_id = UserId(int(job.payload["owner_user_id"]))
        chat_id = int(job.payload["chat_id"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValidationError("durable URL content payload is invalid") from error
    if not url or chat_id == 0:
        raise ValidationError("durable URL content payload is invalid")
    return action, url, owner_user_id, chat_id
