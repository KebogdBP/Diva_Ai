# ruff: noqa: RUF001
"""Durable Advanced AI workflows for OCR, documents and images."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.billing import BillingService
from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import (
    ArtifactDelivery,
    ArtifactStore,
    DeliveryTarget,
    IncomingContent,
)
from diva.application.ports.transactions import UnitOfWork
from diva.application.usage import OperationUsageService
from diva.core.artifacts import Artifact, ArtifactRole
from diva.core.capabilities import CapabilityRegistry
from diva.core.errors import (
    CapabilityDisabledError,
    ConflictError,
    ForbiddenError,
    LimitExceededError,
    NotFoundError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, JobId, OperationId, UserId, UuidFactory
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.time import Clock
from diva.core.usage import OperationUsage
from diva.intelligence.document_ai import (
    CommentAnalysis,
    CommentAnswer,
    CommentSummary,
    DocumentComparison,
    DocumentIntelligenceService,
    DocumentUnderstanding,
    OCRProvider,
    OCRResult,
)
from diva.intelligence.image_ai import ImageAIService, ImageAITask
from diva.intelligence.language import ModelUsage

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class AdvancedTask(StrEnum):
    OCR = "ocr"
    UNDERSTAND = "understand"
    COMPARE = "compare"
    EXTRACT = "extract"
    UPSCALE = "upscale"
    REMOVE_BACKGROUND = "remove_background"
    STYLE = "style"
    GENERATE = "generate"
    COMMENTS_ANALYZE = "comments_analyze"
    COMMENTS_SUMMARIZE = "comments_summary"
    COMMENTS_POPULAR = "comments_popular"
    COMMENTS_ANSWER = "comments_answer"


@dataclass(frozen=True, slots=True)
class AdvancedActionResult:
    operation_id: OperationId
    duplicate: bool
    queued: bool


class AdvancedGateway(Protocol):
    def available_tasks(self, artifact: Artifact) -> tuple[AdvancedTask, ...]: ...

    async def enqueue(
        self,
        task: AdvancedTask,
        artifact_ids: tuple[ArtifactId, ...],
        argument: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> AdvancedActionResult: ...


class DurableAdvancedService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        billing: BillingService,
        usage: OperationUsageService,
        ocr: OCRProvider,
        documents: DocumentIntelligenceService | None,
        images: ImageAIService | None,
        store: ArtifactStore,
        intake: FileIntakeService,
        delivery: ArtifactDelivery,
        capabilities: CapabilityRegistry,
        result_policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        *,
        max_image_input_bytes: int = 20 * 1024 * 1024,
        enforce_entitlement: bool = True,
        text_delivery: ArtifactDelivery | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._billing = billing
        self._usage = usage
        self._ocr = ocr
        self._documents = documents
        self._images = images
        self._store = store
        self._intake = intake
        self._delivery = delivery
        self._capabilities = capabilities
        self._result_policy = result_policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._max_image_input_bytes = max_image_input_bytes
        self._enforce_entitlement = enforce_entitlement
        self._text_delivery = text_delivery or delivery

    def available_tasks(self, artifact: Artifact) -> tuple[AdvancedTask, ...]:
        available: list[AdvancedTask] = []
        for task in AdvancedTask:
            if task in {
                AdvancedTask.COMPARE,
                AdvancedTask.GENERATE,
                AdvancedTask.COMMENTS_ANALYZE,
                AdvancedTask.COMMENTS_SUMMARIZE,
                AdvancedTask.COMMENTS_POPULAR,
                AdvancedTask.COMMENTS_ANSWER,
            }:
                continue
            capability = self._capabilities.get(f"advanced.{task.value}")
            if capability.enabled and artifact.kind in capability.input_kinds:
                available.append(task)
        return tuple(available)

    async def enqueue(
        self,
        task: AdvancedTask,
        artifact_ids: tuple[ArtifactId, ...],
        argument: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> AdvancedActionResult:
        self._validate_request(task, artifact_ids, argument)
        for artifact_id in artifact_ids:
            self._artifact(artifact_id, owner_user_id)
        if chat_id == 0:
            raise ValidationError("advanced AI delivery chat ID must not be zero")
        capability = self._capabilities.get(f"advanced.{task.value}")
        if not capability.enabled:
            raise CapabilityDisabledError("advanced AI capability is disabled")
        if self._enforce_entitlement:
            await asyncio.to_thread(
                self._billing.require_entitlement,
                owner_user_id,
                capability.entitlement,
            )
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
                "handler": "advanced",
                "task": task.value,
                "artifact_ids": ",".join(str(item) for item in artifact_ids),
                "argument": argument.strip(),
                "owner_user_id": str(owner_user_id),
                "chat_id": str(chat_id),
            },
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, job)
        return AdvancedActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    async def handle(self, job: Job) -> None:
        task, artifact_ids, argument, owner_user_id, chat_id = _payload(job)
        operation = self._operation(job.operation_id)
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("advanced AI job belongs to another user")
        if operation.status is OperationStatus.SUCCEEDED:
            return
        result_artifact = self._result_artifact(operation.id, owner_user_id)
        if operation.status is OperationStatus.RUNNING and result_artifact is None:
            inputs = tuple(self._artifact(item, owner_user_id) for item in artifact_ids)
            result = await self._generate(operation, task, inputs, argument)
            result_artifact = await self._intake.ingest(
                _BytesContentSource(*result),
                operation_id=operation.id,
                owner_user_id=owner_user_id,
                policy=self._result_policy,
                role=ArtifactRole.RESULT,
            )
        if operation.status is OperationStatus.RUNNING:
            operation = self._transition(operation, OperationStatus.DELIVERING)
        if operation.status is not OperationStatus.DELIVERING or result_artifact is None:
            raise ConflictError("advanced AI operation cannot be delivered")
        result_delivery = self._text_delivery if task in _CHAT_TEXT_TASKS else self._delivery
        await result_delivery.deliver(result_artifact, DeliveryTarget(chat_id))
        self._transition(operation, OperationStatus.SUCCEEDED)

    async def _generate(
        self,
        operation: Operation,
        task: AdvancedTask,
        inputs: tuple[Artifact, ...],
        argument: str,
    ) -> tuple[str, str, bytes]:
        if task is AdvancedTask.OCR:
            ocr_result = await self._ocr.recognize(inputs[0])
            self._record_ocr(operation, inputs[0], ocr_result)
            return "ocr.txt", "text/plain", _ocr_text(ocr_result).encode()
        if task in _DOCUMENT_TASKS:
            if self._documents is None:
                raise CapabilityDisabledError("document AI provider is disabled")
            ocr_results = tuple([await self._ocr.recognize(item) for item in inputs])
            for artifact, result in zip(inputs, ocr_results, strict=True):
                self._record_ocr(operation, artifact, result)
            if task is AdvancedTask.UNDERSTAND:
                understanding = await self._documents.understand(ocr_results[0])
                rendered_text = _render_understanding(understanding)
                provider, model, model_usage = (
                    understanding.provider,
                    understanding.model,
                    understanding.usage,
                )
            elif task is AdvancedTask.COMPARE:
                comparison = await self._documents.compare(ocr_results[0], ocr_results[1])
                rendered_text = _render_comparison(comparison)
                provider, model, model_usage = (
                    comparison.provider,
                    comparison.model,
                    comparison.usage,
                )
            elif task is AdvancedTask.EXTRACT:
                fields = tuple(item.strip() for item in argument.split(","))
                extraction = await self._documents.extract(ocr_results[0], fields)
                rendered_text = _render_extraction(extraction.values)
                provider, model, model_usage = (
                    extraction.provider,
                    extraction.model,
                    extraction.usage,
                )
            elif task is AdvancedTask.COMMENTS_ANALYZE:
                analysis = await self._documents.analyze_comments(ocr_results[0])
                rendered_text = _render_comment_analysis(analysis)
                provider, model, model_usage = analysis.provider, analysis.model, analysis.usage
            elif task is AdvancedTask.COMMENTS_SUMMARIZE:
                summary = await self._documents.summarize_comments(ocr_results[0])
                rendered_text = _render_comment_summary(summary)
                provider, model, model_usage = summary.provider, summary.model, summary.usage
            elif task is AdvancedTask.COMMENTS_ANSWER:
                answer = await self._documents.answer_comments(ocr_results[0], argument)
                rendered_text = _render_comment_answer(answer)
                provider, model, model_usage = answer.provider, answer.model, answer.usage
            else:
                return (
                    "popular-comments.txt",
                    "text/plain",
                    _render_popular_comments(ocr_results[0]).encode(),
                )
            self._record_model(operation, provider, model, model_usage)
            return f"{task.value}.txt", "text/plain", rendered_text.encode()
        if self._images is None:
            raise CapabilityDisabledError("image AI provider is disabled")
        image_task = ImageAITask(task.value)
        content = mime_type = None
        if image_task is not ImageAITask.GENERATE:
            content = await self._read_image(inputs[0])
            mime_type = inputs[0].mime_type
        response = await self._images.process(
            image_task,
            prompt=argument or "Preserve the subject and visual identity.",
            input_image=content,
            input_mime_type=mime_type,
        )
        self._usage.record(
            OperationUsage(
                operation.id,
                "image",
                response.provider,
                response.model,
                response.input_units,
                response.output_units,
                response.cost_microunits,
                operation.created_at,
            )
        )
        return f"{task.value}.png", response.mime_type, response.content

    async def _read_image(self, artifact: Artifact) -> bytes:
        content = bytearray()
        async for chunk in self._store.read_chunks(artifact):
            content.extend(chunk)
            if len(content) > self._max_image_input_bytes:
                raise LimitExceededError("advanced image input exceeds its byte limit")
        return bytes(content)

    def _record_ocr(self, operation: Operation, artifact: Artifact, result: OCRResult) -> None:
        self._usage.record(
            OperationUsage(
                operation.id,
                f"ocr:{artifact.id}",
                result.provider,
                result.model,
                result.input_units,
                sum(len(page.text) for page in result.pages),
                result.cost_microunits,
                operation.created_at,
            )
        )

    def _record_model(
        self,
        operation: Operation,
        provider: str,
        model: str,
        usage: ModelUsage,
    ) -> None:
        self._usage.record(
            OperationUsage(
                operation.id,
                "model",
                provider,
                model,
                usage.input_tokens,
                usage.output_tokens,
                usage.cost_microunits,
                operation.created_at,
            )
        )

    @staticmethod
    def _validate_request(
        task: AdvancedTask,
        artifact_ids: tuple[ArtifactId, ...],
        argument: str,
    ) -> None:
        expected = 0 if task is AdvancedTask.GENERATE else 2 if task is AdvancedTask.COMPARE else 1
        if len(artifact_ids) != expected:
            raise ValidationError(f"advanced AI task requires {expected} input artifacts")
        if (
            task
            in {
                AdvancedTask.EXTRACT,
                AdvancedTask.STYLE,
                AdvancedTask.GENERATE,
                AdvancedTask.COMMENTS_ANSWER,
            }
            and not argument.strip()
        ):
            raise ValidationError("advanced AI task requires an argument")

    def _artifact(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)
        if artifact is None:
            raise NotFoundError("advanced AI input artifact does not exist")
        return artifact

    def _operation(self, operation_id: OperationId) -> Operation:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("advanced AI operation does not exist")
        return operation

    def _result_artifact(self, operation_id: OperationId, owner_user_id: UserId) -> Artifact | None:
        with self._unit_of_work_factory() as unit_of_work:
            artifacts = unit_of_work.artifacts.list_for_operation(operation_id)
        if not artifacts:
            return None
        if len(artifacts) != 1 or artifacts[0].owner_user_id != owner_user_id:
            raise ConflictError("advanced AI operation has invalid result artifacts")
        return artifacts[0]

    def _transition(self, operation: Operation, target: OperationStatus) -> Operation:
        updated = operation.transition_to(target, at=self._clock.now())
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.operations.save(updated, expected_updated_at=operation.updated_at)
            unit_of_work.commit()
        return updated


class QueuedAdvanced:
    def __init__(self, service: DurableAdvancedService) -> None:
        self._service = service

    def available_tasks(self, artifact: Artifact) -> tuple[AdvancedTask, ...]:
        return self._service.available_tasks(artifact)

    async def enqueue(
        self,
        task: AdvancedTask,
        artifact_ids: tuple[ArtifactId, ...],
        argument: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> AdvancedActionResult:
        return await self._service.enqueue(
            task,
            artifact_ids,
            argument,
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


def _payload(job: Job) -> tuple[AdvancedTask, tuple[ArtifactId, ...], str, UserId, int]:
    try:
        task = AdvancedTask(job.payload["task"])
        raw_ids = job.payload["artifact_ids"]
        artifact_ids = tuple(ArtifactId.parse(item) for item in raw_ids.split(",") if item)
        argument = job.payload["argument"]
        owner_user_id = UserId(int(job.payload["owner_user_id"]))
        chat_id = int(job.payload["chat_id"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValidationError("durable advanced AI payload is invalid") from error
    DurableAdvancedService._validate_request(task, artifact_ids, argument)
    if chat_id == 0:
        raise ValidationError("durable advanced AI payload is invalid")
    return task, artifact_ids, argument, owner_user_id, chat_id


def _ocr_text(result: OCRResult) -> str:
    return "\n\n".join(f"--- Page {page.number} ---\n{page.text}" for page in result.pages)


_DOCUMENT_TASKS = frozenset(
    {
        AdvancedTask.UNDERSTAND,
        AdvancedTask.COMPARE,
        AdvancedTask.EXTRACT,
        AdvancedTask.COMMENTS_ANALYZE,
        AdvancedTask.COMMENTS_SUMMARIZE,
        AdvancedTask.COMMENTS_POPULAR,
        AdvancedTask.COMMENTS_ANSWER,
    }
)
_CHAT_TEXT_TASKS = _DOCUMENT_TASKS


def _section(title: str, values: tuple[str, ...]) -> str:
    if not values:
        return f"{title}\n• Не обнаружено"
    return f"{title}\n" + "\n".join(f"• {item}" for item in values)


def _render_understanding(result: DocumentUnderstanding) -> str:
    return "\n\n".join(
        (
            f"🧠 Что я поняла\n{result.overview}",
            _section("✨ Главное", result.key_points),
            _section("⚠️ На что обратить внимание", result.warnings),
        )
    )


def _render_comparison(result: DocumentComparison) -> str:
    return "\n\n".join(
        (
            _section("🤝 Что совпадает", result.similarities),
            _section("🔎 Что отличается", result.differences),
        )
    )


def _render_extraction(values: Mapping[str, str | None]) -> str:
    lines = ["📋 Найденные данные"]
    lines.extend(
        f"• {field}: {value if value is not None else 'не найдено'}"
        for field, value in values.items()
    )
    return "\n".join(lines)


def _render_comment_analysis(result: CommentAnalysis) -> str:
    return "\n\n".join(
        (
            f"🧠 Анализ мнений\n{result.overview}",
            _section("💬 Главные темы", result.themes),
            _section("👍 Что понравилось", result.positive_views),
            _section("👎 Что не понравилось", result.negative_views),
            _section("⚖️ Где мнения разошлись", result.disagreements),
            _section("💡 Полезные сигналы от аудитории", result.audience_signals),
        )
    )


def _render_comment_summary(result: CommentSummary) -> str:
    return "\n\n".join(
        (
            f"📝 О чём весь разговор\n{result.summary}",
            _section("🤝 В чём согласны", result.agreements),
            _section("⚖️ О чём спорят", result.disagreements),
            f"🎭 Общий настрой\n{result.mood}",
        )
    )


def _render_comment_answer(result: CommentAnswer) -> str:
    return "\n\n".join(
        (
            f"💜 Мой ответ по комментариям\n{result.answer}",
            _section("🔎 На чём основан ответ", result.evidence),
            "Продолжайте задавать вопросы — я сохраняю контекст этих комментариев 30 минут.",
        )
    )


_COMMENT_HEADER = re.compile(r"^(?P<author>.+?)\s+·\s+👍\s+(?P<likes>\d+)\s*$")


def _render_popular_comments(result: OCRResult, *, limit: int = 10) -> str:
    text = "\n".join(page.text for page in result.pages)
    ranked: list[tuple[int, str, str]] = []
    for block in text.split("\n\n---\n\n"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        match = _COMMENT_HEADER.match(lines[0])
        if match is None:
            continue
        ranked.append((int(match.group("likes")), match.group("author"), " ".join(lines[1:])))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return "⭐ Я не нашла отметки популярности в этих комментариях."
    lines = ["⭐ Самые популярные комментарии"]
    for index, (likes, author, comment) in enumerate(ranked[:limit], start=1):
        excerpt = comment if len(comment) <= 500 else f"{comment[:497]}…"
        lines.append(f"\n{index}. {author} · 👍 {likes}\n{excerpt}")
    return "\n".join(lines)
