"""Durable queue boundary for user-triggered media work."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Protocol

from diva.application.durable_jobs import DurableJobService
from diva.application.file_intake import IntakePolicy
from diva.application.media_actions import (
    MEDIA_ACTION_CAPABILITIES,
    TRIM_MEDIA_ACTIONS,
    MediaAction,
    MediaActionHandler,
    MediaActionResult,
    MediaDownloadHandler,
    MultiMediaActionHandler,
    TrimMediaActionHandler,
    normalized_download_quality,
    supported_media_actions,
)
from diva.application.media_workflow import MediaSourceFactory, MediaWorkflow
from diva.application.ports.files import ContentSource, DeliveryTarget
from diva.application.ports.media import ProgressCallback
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact
from diva.core.capabilities import CapabilityRegistry, RetryPolicy
from diva.core.errors import (
    CapabilityDisabledError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, JobId, OperationId, UserId, UuidFactory
from diva.core.jobs import Job
from diva.core.media import MediaProgress, TimeRange
from diva.core.operations import Operation
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class MediaProgressSession(Protocol):
    async def report(self, progress: MediaProgress) -> None: ...

    async def succeeded(self) -> None: ...

    async def failed(self) -> None: ...

    async def cancelled(self) -> None: ...


class MediaProgressNotifier(Protocol):
    async def begin(self, job: Job) -> MediaProgressSession | None: ...


class DurableMediaService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        jobs: DurableJobService,
        workflow: MediaWorkflow,
        action_handlers: Mapping[MediaAction, MediaActionHandler],
        download_handlers: Mapping[str, MediaDownloadHandler],
        capabilities: CapabilityRegistry,
        policy: IntakePolicy,
        clock: Clock,
        uuid_factory: UuidFactory,
        multi_action_handlers: Mapping[MediaAction, MultiMediaActionHandler] | None = None,
        progress_notifier: MediaProgressNotifier | None = None,
        trim_action_handlers: Mapping[MediaAction, TrimMediaActionHandler] | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._jobs = jobs
        self._workflow = workflow
        self._action_handlers = dict(action_handlers)
        self._download_handlers = dict(download_handlers)
        self._capabilities = capabilities
        self._policy = policy
        self._clock = clock
        self._uuid_factory = uuid_factory
        self._multi_action_handlers = dict(multi_action_handlers or {})
        self._progress_notifier = progress_notifier
        self._trim_action_handlers = dict(trim_action_handlers or {})

    def available_actions(self, artifact: Artifact) -> tuple[MediaAction, ...]:
        return tuple(
            action
            for action in supported_media_actions(artifact)
            if action in self._action_handlers
            or action in self._trim_action_handlers
            or action in self._multi_action_handlers
        )

    def source_url(
        self,
        operation_id: OperationId,
        *,
        owner_user_id: UserId,
    ) -> str | None:
        """Return the persisted URL for an owned download operation."""

        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
            if operation is None or operation.owner_user_id != owner_user_id:
                return None
            jobs = unit_of_work.jobs.list_for_operation(operation_id)
        for job in jobs:
            if job.payload.get("handler") != "media" or job.payload.get("kind") != "download":
                continue
            url = job.payload.get("url", "").strip()
            if url:
                return url
        return None

    async def enqueue_action(
        self,
        action: MediaAction,
        artifact_id: ArtifactId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        time_range: TimeRange | None = None,
    ) -> MediaActionResult:
        artifact = self._artifact(artifact_id, owner_user_id)
        if action not in supported_media_actions(artifact):
            raise UnsupportedInputError("media action does not support this artifact")
        if action in TRIM_MEDIA_ACTIONS:
            if action not in self._trim_action_handlers:
                raise CapabilityDisabledError("media action is disabled")
            if time_range is None:
                raise ValidationError("trim action requires a time range")
        else:
            if action not in self._action_handlers:
                raise CapabilityDisabledError("media action is disabled")
            if time_range is not None:
                raise ValidationError("time range is only supported for trim actions")
        capability_id = MEDIA_ACTION_CAPABILITIES[action]
        payload = {
            "handler": "media",
            "kind": "action",
            "action": action.value,
            "artifact_id": str(artifact.id),
            "owner_user_id": str(owner_user_id),
            "chat_id": str(chat_id),
        }
        if time_range is not None:
            payload["trim_start_ms"] = str(time_range.start_ms)
            payload["trim_end_ms"] = str(time_range.end_ms)
        return self._enqueue(
            capability_id,
            owner_user_id,
            chat_id,
            idempotency_key,
            payload,
        )

    async def enqueue_download(
        self,
        module: str,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        video_height: int | None = None,
        audio_bitrate_kbps: int | None = None,
        time_range: TimeRange | None = None,
    ) -> MediaActionResult:
        if module not in self._download_handlers:
            raise CapabilityDisabledError("media download is disabled")
        video_height, audio_bitrate_kbps = normalized_download_quality(
            module, video_height, audio_bitrate_kbps
        )
        payload = {
            "handler": "media",
            "kind": "download",
            "module": module,
            "url": url,
            "owner_user_id": str(owner_user_id),
            "chat_id": str(chat_id),
        }
        if video_height is not None:
            payload["video_height"] = str(video_height)
        if audio_bitrate_kbps is not None:
            payload["audio_bitrate_kbps"] = str(audio_bitrate_kbps)
        if time_range is not None:
            payload["trim_start_ms"] = str(time_range.start_ms)
            payload["trim_end_ms"] = str(time_range.end_ms)
        capability_id = "audio.download" if module == "audio_playlist" else f"{module}.download"
        return self._enqueue(
            capability_id,
            owner_user_id,
            chat_id,
            idempotency_key,
            payload,
        )

    async def enqueue_multi_action(
        self,
        action: MediaAction,
        artifact_ids: tuple[ArtifactId, ...],
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
    ) -> MediaActionResult:
        if not artifact_ids:
            raise ValidationError("multi-artifact action requires inputs")
        for artifact_id in artifact_ids:
            self._artifact(artifact_id, owner_user_id)
        if action not in self._multi_action_handlers:
            raise CapabilityDisabledError("multi-artifact action is disabled")
        return self._enqueue(
            MEDIA_ACTION_CAPABILITIES[action],
            owner_user_id,
            chat_id,
            idempotency_key,
            {
                "handler": "media",
                "kind": "multi_action",
                "action": action.value,
                "artifact_ids": ",".join(str(item) for item in artifact_ids),
                "owner_user_id": str(owner_user_id),
                "chat_id": str(chat_id),
            },
        )

    async def handle(self, job: Job) -> None:
        try:
            owner_user_id = UserId(int(job.payload["owner_user_id"]))
            chat_id = int(job.payload["chat_id"])
            kind = job.payload["kind"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValidationError("durable media payload is invalid") from error

        if kind == "action":
            source_factory = self._action_source(job, owner_user_id)
        elif kind == "multi_action":
            source_factory = self._multi_action_source(job, owner_user_id)
        elif kind == "download":
            source_factory = self._download_source(job)
        else:
            raise ValidationError("durable media kind is invalid")
        progress_session = await self._begin_progress(job)
        try:
            await self._workflow.execute_existing(
                source_factory,
                operation_id=job.operation_id,
                owner_user_id=owner_user_id,
                target=DeliveryTarget(chat_id),
                policy=self._policy,
                progress_callback=(None if progress_session is None else progress_session.report),
                defer_failure_terminal=True,
            )
        except asyncio.CancelledError:
            await _notify_progress(progress_session, "cancelled")
            raise
        except BaseException:
            await _notify_progress(progress_session, "failed")
            raise
        else:
            await _notify_progress(progress_session, "succeeded")

    async def _begin_progress(self, job: Job) -> MediaProgressSession | None:
        if self._progress_notifier is None:
            return None
        try:
            return await self._progress_notifier.begin(job)
        except Exception:
            return None

    def _enqueue(
        self,
        capability_id: str,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        payload: Mapping[str, str],
    ) -> MediaActionResult:
        if chat_id == 0:
            raise ValidationError("delivery chat ID must not be zero")
        capability = self._capabilities.get(capability_id)
        if not capability.enabled:
            raise CapabilityDisabledError("media capability is disabled")
        now = self._clock.now()
        operation = Operation.create(
            operation_id=OperationId.new(self._uuid_factory),
            owner_user_id=owner_user_id,
            capability_id=capability_id,
            idempotency_key=idempotency_key,
            now=now,
        )
        max_attempts = 3 if capability.retry_policy is RetryPolicy.TRANSIENT else 1
        queued = Job.create(
            job_id=JobId.new(self._uuid_factory),
            operation_id=operation.id,
            resource_class=capability.resource_class,
            queue=capability.queue,
            max_attempts=max_attempts,
            payload=payload,
            now=now,
        )
        persisted, created = self._jobs.enqueue_operation(operation, queued)
        return MediaActionResult(
            persisted.operation_id,
            duplicate=not created,
            queued=not persisted.status.is_terminal,
        )

    def _artifact(self, artifact_id: ArtifactId, owner_user_id: UserId) -> Artifact:
        with self._unit_of_work_factory() as unit_of_work:
            artifact = unit_of_work.artifacts.get_for_owner(artifact_id, owner_user_id)
        if artifact is None or artifact.is_expired(at=self._clock.now()):
            raise NotFoundError("media artifact does not exist or has expired")
        return artifact

    def _action_source(self, job: Job, owner_user_id: UserId) -> MediaSourceFactory:
        try:
            action = MediaAction(job.payload["action"])
            artifact_id = ArtifactId.parse(job.payload["artifact_id"])
        except (KeyError, ValueError) as error:
            raise ValidationError("durable media action payload is invalid") from error
        artifact = self._artifact(artifact_id, owner_user_id)
        if action not in supported_media_actions(artifact):
            raise UnsupportedInputError("media action does not support this artifact")
        if action in TRIM_MEDIA_ACTIONS:
            try:
                handler = self._trim_action_handlers[action]
                time_range = _optional_time_range(job.payload)
            except KeyError as error:
                raise CapabilityDisabledError("media action is disabled") from error
            if time_range is None:
                raise ValidationError("durable media trim payload is invalid")

            async def source(progress: ProgressCallback) -> ContentSource:
                return await handler(artifact, time_range, progress)

        else:
            if _optional_time_range(job.payload) is not None:
                raise ValidationError("durable media action trim payload is invalid")
            try:
                regular_handler = self._action_handlers[action]
            except KeyError as error:
                raise CapabilityDisabledError("media action is disabled") from error

            async def source(progress: ProgressCallback) -> ContentSource:
                return await regular_handler(artifact, progress)

        return source

    def _download_source(self, job: Job) -> MediaSourceFactory:
        try:
            module = job.payload["module"]
            url = job.payload["url"]
            handler = self._download_handlers[module]
            video_height = _optional_int(job.payload.get("video_height"))
            audio_bitrate_kbps = _optional_int(job.payload.get("audio_bitrate_kbps"))
            time_range = _optional_time_range(job.payload)
            video_height, audio_bitrate_kbps = normalized_download_quality(
                module, video_height, audio_bitrate_kbps
            )
        except (KeyError, ValueError) as error:
            raise ValidationError("durable media download payload is invalid") from error

        async def source(progress: ProgressCallback) -> ContentSource:
            return await handler(url, video_height, audio_bitrate_kbps, time_range, progress)

        return source

    def _multi_action_source(self, job: Job, owner_user_id: UserId) -> MediaSourceFactory:
        try:
            action = MediaAction(job.payload["action"])
            artifact_ids = tuple(
                ArtifactId.parse(value) for value in job.payload["artifact_ids"].split(",")
            )
            handler = self._multi_action_handlers[action]
        except (KeyError, ValueError) as error:
            raise ValidationError("durable multi-artifact payload is invalid") from error
        if not artifact_ids:
            raise ValidationError("durable multi-artifact payload is invalid")
        artifacts = tuple(self._artifact(item, owner_user_id) for item in artifact_ids)

        async def source(progress: ProgressCallback) -> ContentSource:
            return await handler(artifacts, progress)

        return source


class QueuedMediaActions:
    def __init__(self, service: DurableMediaService) -> None:
        self._service = service

    def available_actions(self, artifact: Artifact) -> tuple[MediaAction, ...]:
        return self._service.available_actions(artifact)

    async def execute(
        self,
        action: MediaAction,
        artifact_id: ArtifactId,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        progress: ProgressCallback | None = None,
        time_range: TimeRange | None = None,
    ) -> MediaActionResult:
        return await self._service.enqueue_action(
            action,
            artifact_id,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            time_range=time_range,
        )

    async def execute_many(
        self,
        action: MediaAction,
        artifact_ids: tuple[ArtifactId, ...],
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        progress: ProgressCallback | None = None,
    ) -> MediaActionResult:
        return await self._service.enqueue_multi_action(
            action,
            artifact_ids,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
        )


class QueuedMediaDownloads:
    def __init__(self, service: DurableMediaService) -> None:
        self._service = service

    async def source_url(
        self,
        operation_id: OperationId,
        *,
        owner_user_id: UserId,
    ) -> str | None:
        return self._service.source_url(operation_id, owner_user_id=owner_user_id)

    async def execute(
        self,
        module: str,
        url: str,
        *,
        owner_user_id: UserId,
        chat_id: int,
        idempotency_key: str,
        video_height: int | None = None,
        audio_bitrate_kbps: int | None = None,
        time_range: TimeRange | None = None,
        progress: ProgressCallback | None = None,
    ) -> MediaActionResult:
        return await self._service.enqueue_download(
            module,
            url,
            owner_user_id=owner_user_id,
            chat_id=chat_id,
            idempotency_key=idempotency_key,
            video_height=video_height,
            audio_bitrate_kbps=audio_bitrate_kbps,
            time_range=time_range,
        )


def _optional_int(value: str | None) -> int | None:
    return None if value is None else int(value)


def _optional_time_range(payload: Mapping[str, str]) -> TimeRange | None:
    raw_start = payload.get("trim_start_ms")
    raw_end = payload.get("trim_end_ms")
    if raw_start is None and raw_end is None:
        return None
    if raw_start is None or raw_end is None:
        raise ValidationError("durable media trim payload is incomplete")
    return TimeRange(int(raw_start), int(raw_end))


async def _notify_progress(
    session: MediaProgressSession | None,
    method: str,
) -> None:
    if session is None:
        return
    try:
        callback = getattr(session, method)
        await callback()
    except Exception:
        return
