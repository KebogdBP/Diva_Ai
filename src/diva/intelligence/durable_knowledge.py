"""Durable queue boundary for transcript summaries, chapters and grounded answers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import ArtifactDelivery, DeliveryTarget, IncomingContent
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import (
    CapabilityDisabledError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from diva.core.identifiers import JobId, OperationId, TranscriptId, UserId, UuidFactory
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock
from diva.core.transcripts import Transcript
from diva.intelligence.knowledge import KnowledgeService
from diva.intelligence.knowledge_exports import render_answer, render_chapters, render_summary
from diva.intelligence.language import SummaryStyle

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class KnowledgeTask(StrEnum):
    SUMMARY = "summary"
    CHAPTERS = "chapters"
    ANSWER = "answer"


@dataclass(frozen=True, slots=True)
class KnowledgeActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool


class KnowledgeGateway(Protocol):
    async def summarize(
        self,
        transcript_id: TranscriptId,
        style: SummaryStyle,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult: ...

    async def chapters(
        self,
        transcript_id: TranscriptId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult: ...

    async def answer(
        self,
        transcript_id: TranscriptId,
        question: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult: ...


class DurableKnowledgeService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        knowledge: KnowledgeService,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        capabilities: CapabilityRegistry,
        result_policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        text_delivery: ArtifactDelivery | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._knowledge = knowledge
        self._intake = intake
        self._capabilities = capabilities
        self._result_policy = result_policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._text_delivery = text_delivery or delivery

    async def enqueue_summary(
        self,
        transcript_id: TranscriptId,
        style: SummaryStyle,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        return self._enqueue(
            KnowledgeTask.SUMMARY,
            transcript_id,
            owner_user_id,
            chat_id,
            idempotency_key,
            {"style": style.value},
        )

    async def enqueue_chapters(
        self,
        transcript_id: TranscriptId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        return self._enqueue(
            KnowledgeTask.CHAPTERS,
            transcript_id,
            owner_user_id,
            chat_id,
            idempotency_key,
            {},
        )

    async def enqueue_answer(
        self,
        transcript_id: TranscriptId,
        question: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        normalized = question.strip()
        if not normalized:
            raise ValidationError("question must not be empty")
        return self._enqueue(
            KnowledgeTask.ANSWER,
            transcript_id,
            owner_user_id,
            chat_id,
            idempotency_key,
            {"question": normalized},
        )

    def _enqueue(
        self,
        task: KnowledgeTask,
        transcript_id: TranscriptId,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        extra_payload: dict[str, str],
    ) -> KnowledgeActionResult:
        self._transcript(transcript_id, owner_user_id)
        if chat_id == 0:
            raise ValidationError("delivery chat ID must not be zero")
        capability = self._capabilities.get(f"knowledge.{task.value}")
        if not capability.enabled:
            raise CapabilityDisabledError("knowledge capability is disabled")
        now = self._clock.now()
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id=capability.id,
            idempotency_key=idempotency_key,
            now=now,
        )
        payload = {
            "handler": "knowledge",
            "task": task.value,
            "transcript_id": str(transcript_id),
            "owner_user_id": str(owner_user_id),
            "chat_id": str(chat_id),
            **extra_payload,
        }
        job = Job.create(
            job_id=JobId.new(self._uuid_factory),
            operation_id=operation.id,
            resource_class=capability.resource_class,
            queue=capability.queue,
            max_attempts=3,
            payload=payload,
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, job)
        return KnowledgeActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    async def handle(self, job: Job) -> None:
        task, transcript_id, owner_user_id, chat_id = _payload(job)
        operation = self._operation(job.operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("knowledge job belongs to another user")
        if operation.status is OperationStatus.SUCCEEDED:
            return
        result_artifact = self._result_artifact(operation.id, owner_user_id)
        if operation.status is OperationStatus.RUNNING and result_artifact is None:
            transcript = self._transcript(transcript_id, owner_user_id)
            filename, content = await self._generate(task, transcript, job.payload)
            result_artifact = await self._intake.ingest(
                _TextContentSource(filename, content),
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                policy=self._result_policy,
                role=ArtifactRole.RESULT,
            )
        if operation.status is OperationStatus.RUNNING:
            operation = self._transition(operation, OperationStatus.DELIVERING)
        if operation.status is not OperationStatus.DELIVERING or result_artifact is None:
            raise ConflictError("knowledge operation cannot be delivered")
        await self._text_delivery.deliver(result_artifact, DeliveryTarget(chat_id))
        self._transition(operation, OperationStatus.SUCCEEDED)

    async def _generate(
        self,
        task: KnowledgeTask,
        transcript: Transcript,
        payload: Mapping[str, str],
    ) -> tuple[str, bytes]:
        if task is KnowledgeTask.SUMMARY:
            try:
                style = SummaryStyle(payload["style"])
            except (KeyError, ValueError) as error:
                raise ValidationError("knowledge summary style is invalid") from error
            summary = await self._knowledge.summarize(transcript, style)
            return f"summary-{transcript.id}-{style.value}.txt", render_summary(summary, transcript)
        if task is KnowledgeTask.CHAPTERS:
            chapters = await self._knowledge.chapters(transcript)
            return f"chapters-{transcript.id}.txt", render_chapters(chapters, transcript)
        try:
            question = payload["question"]
        except KeyError as error:
            raise ValidationError("knowledge answer question is missing") from error
        answer = await self._knowledge.answer(transcript, question)
        return f"answer-{transcript.id}.txt", render_answer(answer, transcript)

    def _transcript(self, transcript_id: TranscriptId, owner_user_id: UserId) -> Transcript:
        with self._unit_of_work_factory() as unit_of_work:
            transcript = unit_of_work.transcripts.get(transcript_id)
        if transcript is None:
            raise NotFoundError("transcript does not exist")
        if transcript.owner_user_id != owner_user_id:
            raise ForbiddenError("transcript belongs to another user")
        return transcript

    def _operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("knowledge operation does not exist")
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
            raise ConflictError("knowledge operation has invalid result artifacts")
        return artifacts[0]

    def _transition(self, operation: Operation, target: OperationStatus) -> Operation:
        updated = operation.transition_to(target, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated


class QueuedKnowledge:
    def __init__(self, service: DurableKnowledgeService) -> None:
        self._service = service

    async def summarize(
        self,
        transcript_id: TranscriptId,
        style: SummaryStyle,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        return await self._service.enqueue_summary(
            transcript_id,
            style,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )

    async def chapters(
        self,
        transcript_id: TranscriptId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        return await self._service.enqueue_chapters(
            transcript_id,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )

    async def answer(
        self,
        transcript_id: TranscriptId,
        question: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> KnowledgeActionResult:
        return await self._service.enqueue_answer(
            transcript_id,
            question,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )


class _TextContentSource:
    def __init__(self, filename: str, content: bytes) -> None:
        self._filename = filename
        self._content = content

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._content

        yield IncomingContent(
            self._filename,
            "text/plain",
            len(self._content),
            chunks(),
        )


def _payload(job: Job) -> tuple[KnowledgeTask, TranscriptId, UserId, int]:
    try:
        task = KnowledgeTask(job.payload["task"])
        transcript_id = TranscriptId.parse(job.payload["transcript_id"])
        owner_user_id = UserId(int(job.payload["owner_user_id"]))
        chat_id = int(job.payload["chat_id"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValidationError("durable knowledge payload is invalid") from error
    if chat_id == 0:
        raise ValidationError("durable knowledge payload is invalid")
    return task, transcript_id, owner_user_id, chat_id
