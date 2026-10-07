from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_media import (
    DurableMediaService,
    QueuedMediaActions,
    QueuedMediaDownloads,
)
from diva.application.file_intake import IntakePolicy
from diva.application.media_actions import MediaAction
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import (
    CapabilityDisabledError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.media import TimeRange
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.modules.audio.manifest import audio_capabilities
from diva.modules.documents.manifest import document_capabilities
from diva.modules.video.manifest import video_capabilities

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
ARTIFACT_ID = ArtifactId(UUID("30000000-0000-4000-8000-000000000001"))


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 100

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Workflow:
    def __init__(self) -> None:
        self.calls = []

    async def execute_existing(self, source_factory, **kwargs):
        async def progress(value) -> None:
            return None

        source = await source_factory(progress)
        self.calls.append((source, kwargs))
        return SimpleNamespace()


def setup_service(
    tmp_path: Path,
    *,
    artifact_kind: ArtifactKind = ArtifactKind.VIDEO,
    expired: bool = False,
    action_enabled: bool = True,
    download_enabled: bool = True,
    capabilities_enabled: bool = True,
    multi_enabled: bool = False,
    trim_enabled: bool = False,
    download_module: str = "video",
    progress_notifier=None,
):
    database = tmp_path / "durable-media.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    ids = Ids()
    clock = Clock()
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), clock, ids)
    workflow = Workflow()
    workflow.trim_ranges = []
    workflow.download_calls = []
    source = object()

    async def action_handler(artifact, progress):
        return source

    async def download_handler(url, video_height, audio_bitrate_kbps, time_range, progress):
        workflow.download_calls.append(
            (url, video_height, audio_bitrate_kbps, time_range, progress)
        )
        return source

    async def multi_handler(artifacts, progress):
        return source

    async def trim_handler(artifact, time_range, progress):
        workflow.trim_ranges.append(time_range)
        return source

    capabilities = CapabilityRegistry(
        video_capabilities(enabled=capabilities_enabled)
        + audio_capabilities(enabled=capabilities_enabled)
        + document_capabilities(enabled=capabilities_enabled)
    )
    action_handlers = {MediaAction.VIDEO_CONVERT: action_handler} if action_enabled else {}
    download_handlers = {download_module: download_handler} if download_enabled else {}
    service = DurableMediaService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        workflow,  # type: ignore[arg-type]
        action_handlers,
        download_handlers,
        capabilities,
        IntakePolicy(100, 0, timedelta(hours=1), frozenset({"video/mp4"})),
        clock,
        ids,
        multi_action_handlers=(
            {MediaAction.IMAGE_TO_PDF: multi_handler} if multi_enabled else None
        ),
        progress_notifier=progress_notifier,
        trim_action_handlers=({MediaAction.VIDEO_TRIM: trim_handler} if trim_enabled else None),
    )
    parent = Operation.create(
        operation_id=OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="file.intake",
        idempotency_key="upload:1",
        now=NOW,
    )
    item = Artifact(
        ARTIFACT_ID,
        parent.id,
        UserId(42),
        artifact_kind,
        ArtifactRole.INPUT,
        "workspaces/42/input",
        "input.bin",
        "video/mp4" if artifact_kind is ArtifactKind.VIDEO else "audio/mpeg",
        10,
        "a" * 64,
        NOW - timedelta(hours=2) if expired else NOW,
        NOW - timedelta(hours=1) if expired else NOW + timedelta(hours=1),
        {},
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(parent)
        unit_of_work.artifacts.add(item)
        unit_of_work.commit()
    return service, jobs, workflow, factory, item, source


class ProgressSession:
    def __init__(self) -> None:
        self.outcomes = []

    async def report(self, progress) -> None:
        return None

    async def succeeded(self) -> None:
        self.outcomes.append("succeeded")

    async def failed(self) -> None:
        self.outcomes.append("failed")

    async def cancelled(self) -> None:
        self.outcomes.append("cancelled")


class ProgressNotifier:
    def __init__(self, session: ProgressSession) -> None:
        self.session = session
        self.jobs = []

    async def begin(self, job):
        self.jobs.append(job)
        return self.session


def claim(jobs: DurableJobService, queue: str):
    return jobs.claim(
        queue,
        "worker",
        ClaimPolicy(
            timedelta(seconds=30),
            1,
            {
                ResourceClass.CPU_MEDIA: 1,
                ResourceClass.NETWORK: 1,
                ResourceClass.CPU_DOCUMENTS: 1,
            },
        ),
    )


def test_action_is_enqueued_deduplicated_and_handled(tmp_path: Path) -> None:
    service, jobs, workflow, _, item, source = setup_service(tmp_path)
    gateway = QueuedMediaActions(service)
    assert gateway.available_actions(item) == (MediaAction.VIDEO_CONVERT,)

    first = asyncio.run(
        gateway.execute(
            MediaAction.VIDEO_CONVERT,
            item.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="callback:1",
        )
    )
    duplicate = asyncio.run(
        gateway.execute(
            MediaAction.VIDEO_CONVERT,
            item.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="callback:1",
        )
    )
    lease = claim(jobs, "media_cpu")
    assert lease is not None
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)
    completed_duplicate = asyncio.run(
        gateway.execute(
            MediaAction.VIDEO_CONVERT,
            item.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="callback:1",
        )
    )

    assert first.queued and not first.duplicate
    assert duplicate.queued and duplicate.duplicate
    assert duplicate.operation_id == first.operation_id
    assert completed_duplicate.duplicate and not completed_duplicate.queued
    assert workflow.calls[0][0] is source
    assert workflow.calls[0][1]["operation_id"] == first.operation_id
    assert workflow.calls[0][1]["defer_failure_terminal"] is True


def test_download_is_enqueued_and_handled(tmp_path: Path) -> None:
    service, jobs, workflow, _, _, source = setup_service(tmp_path)
    gateway = QueuedMediaDownloads(service)
    result = asyncio.run(
        gateway.execute(
            "video",
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="download:1",
            time_range=TimeRange(5_000, 15_000),
        )
    )
    lease = claim(jobs, "network")
    assert lease is not None
    asyncio.run(service.handle(lease.job))

    assert result.queued
    assert workflow.calls[0][0] is source
    lease_payload = lease.job.payload
    assert lease_payload["video_height"] == "720"
    assert lease_payload["trim_start_ms"] == "5000"
    assert lease_payload["trim_end_ms"] == "15000"


def test_download_source_url_is_restored_only_for_its_owner(tmp_path: Path) -> None:
    service, _, _, _, _, _ = setup_service(tmp_path)
    gateway = QueuedMediaDownloads(service)
    result = asyncio.run(
        gateway.execute(
            "video",
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="download:return",
        )
    )

    assert (
        asyncio.run(gateway.source_url(result.operation_id, owner_user_id=UserId(42)))
        == "https://example.com/video"
    )
    assert asyncio.run(gateway.source_url(result.operation_id, owner_user_id=UserId(43))) is None


def test_audio_download_trim_is_enqueued_and_restored(tmp_path: Path) -> None:
    service, jobs, workflow, _, _, source = setup_service(tmp_path, download_module="audio")
    selected_range = TimeRange(12_000, 63_000)

    result = asyncio.run(
        service.enqueue_download(
            "audio",
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="audio-trim:1",
            audio_bitrate_kbps=320,
            time_range=selected_range,
        )
    )
    lease = claim(jobs, "network")
    assert lease is not None
    asyncio.run(service.handle(lease.job))

    assert result.queued
    assert lease.job.payload["audio_bitrate_kbps"] == "320"
    assert lease.job.payload["trim_start_ms"] == "12000"
    assert lease.job.payload["trim_end_ms"] == "63000"
    assert workflow.download_calls[0][1:4] == (None, 320, selected_range)
    assert workflow.calls[0][0] is source


def test_audio_playlist_uses_audio_capability_and_persists_module(tmp_path: Path) -> None:
    service, jobs, _, _, _, _ = setup_service(
        tmp_path,
        download_module="audio_playlist",
    )
    result = asyncio.run(
        service.enqueue_download(
            "audio_playlist",
            "https://example.com/playlist",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="audio-playlist:1",
        )
    )
    lease = claim(jobs, "network")

    assert result.queued
    assert lease is not None
    assert lease.job.payload["module"] == "audio_playlist"
    assert lease.job.payload["audio_bitrate_kbps"] == "192"


def test_uploaded_trim_range_is_persisted_and_passed_to_handler(tmp_path: Path) -> None:
    service, jobs, workflow, _, item, source = setup_service(tmp_path, trim_enabled=True)
    selected_range = TimeRange(12_000, 63_000)

    result = asyncio.run(
        service.enqueue_action(
            MediaAction.VIDEO_TRIM,
            item.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="trim:1",
            time_range=selected_range,
        )
    )
    lease = claim(jobs, "media_cpu")
    assert lease is not None
    asyncio.run(service.handle(lease.job))

    assert result.queued
    assert lease.job.payload["trim_start_ms"] == "12000"
    assert lease.job.payload["trim_end_ms"] == "63000"
    assert workflow.trim_ranges == [selected_range]
    assert workflow.calls[0][0] is source

    with pytest.raises(ValidationError, match="requires a time range"):
        asyncio.run(
            service.enqueue_action(
                MediaAction.VIDEO_TRIM,
                item.id,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="trim:missing",
            )
        )


def test_handle_connects_background_progress_and_marks_success(tmp_path: Path) -> None:
    progress = ProgressSession()
    notifier = ProgressNotifier(progress)
    service, jobs, workflow, _, item, _ = setup_service(
        tmp_path,
        progress_notifier=notifier,
    )
    result = asyncio.run(
        service.enqueue_action(
            MediaAction.VIDEO_CONVERT,
            item.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="progress:1",
        )
    )
    lease = claim(jobs, "media_cpu")
    assert lease is not None

    asyncio.run(service.handle(lease.job))

    assert notifier.jobs == [lease.job]
    assert workflow.calls[0][1]["progress_callback"] == progress.report
    assert progress.outcomes == ["succeeded"]
    assert workflow.calls[0][1]["operation_id"] == result.operation_id


def test_multi_artifact_action_is_enqueued_and_handled(tmp_path: Path) -> None:
    service, jobs, workflow, _, item, source = setup_service(
        tmp_path,
        artifact_kind=ArtifactKind.IMAGE,
        multi_enabled=True,
    )
    gateway = QueuedMediaActions(service)
    result = asyncio.run(
        gateway.execute_many(
            MediaAction.IMAGE_TO_PDF,
            (item.id,),
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="images:1",
        )
    )
    lease = claim(jobs, "documents_cpu")
    assert lease is not None
    asyncio.run(service.handle(lease.job))

    assert result.queued
    assert workflow.calls[0][0] is source


def test_multi_artifact_action_validates_inputs_and_handler(tmp_path: Path) -> None:
    service, _, _, _, item, _ = setup_service(tmp_path, artifact_kind=ArtifactKind.IMAGE)
    with pytest.raises(ValidationError, match="requires inputs"):
        asyncio.run(
            service.enqueue_multi_action(
                MediaAction.IMAGE_TO_PDF,
                (),
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="empty",
            )
        )
    with pytest.raises(CapabilityDisabledError, match="multi-artifact"):
        asyncio.run(
            service.enqueue_multi_action(
                MediaAction.IMAGE_TO_PDF,
                (item.id,),
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="disabled",
            )
        )


@pytest.mark.parametrize(
    ("kind", "expired", "owner", "error"),
    [
        (ArtifactKind.AUDIO, False, UserId(42), UnsupportedInputError),
        (ArtifactKind.VIDEO, True, UserId(42), NotFoundError),
        (ArtifactKind.VIDEO, False, UserId(99), NotFoundError),
    ],
)
def test_action_validates_artifact(
    tmp_path: Path,
    kind: ArtifactKind,
    expired: bool,
    owner: UserId,
    error: type[Exception],
) -> None:
    service, _, _, _, item, _ = setup_service(
        tmp_path,
        artifact_kind=kind,
        expired=expired,
    )
    with pytest.raises(error):
        asyncio.run(
            service.enqueue_action(
                MediaAction.VIDEO_CONVERT,
                item.id,
                owner_user_id=owner,
                chat_id=100,
                idempotency_key="callback",
            )
        )


def test_disabled_action_and_download_are_rejected(tmp_path: Path) -> None:
    service, _, _, _, item, _ = setup_service(
        tmp_path,
        action_enabled=False,
        download_enabled=False,
    )
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            service.enqueue_action(
                MediaAction.VIDEO_CONVERT,
                item.id,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="callback",
            )
        )
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            service.enqueue_download(
                "video",
                "https://example.com",
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="download",
            )
        )


def test_enqueue_rejects_zero_chat(tmp_path: Path) -> None:
    service, _, _, _, item, _ = setup_service(tmp_path)
    with pytest.raises(ValidationError, match="chat"):
        asyncio.run(
            service.enqueue_action(
                MediaAction.VIDEO_CONVERT,
                item.id,
                owner_user_id=UserId(42),
                chat_id=0,
                idempotency_key="callback",
            )
        )


def test_enqueue_rejects_disabled_capability(tmp_path: Path) -> None:
    service, _, _, _, item, _ = setup_service(tmp_path, capabilities_enabled=False)
    with pytest.raises(CapabilityDisabledError, match="capability"):
        asyncio.run(
            service.enqueue_action(
                MediaAction.VIDEO_CONVERT,
                item.id,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="callback",
            )
        )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"owner_user_id": "bad", "chat_id": "100", "kind": "action"},
        {"owner_user_id": "42", "chat_id": "100", "kind": "bad"},
        {"owner_user_id": "42", "chat_id": "100", "kind": "action"},
        {
            "owner_user_id": "42",
            "chat_id": "100",
            "kind": "action",
            "action": "bad",
            "artifact_id": str(ARTIFACT_ID),
        },
        {"owner_user_id": "42", "chat_id": "100", "kind": "download"},
        {"owner_user_id": "42", "chat_id": "100", "kind": "multi_action"},
    ],
)
def test_handle_rejects_malformed_payload(tmp_path: Path, payload: dict[str, str]) -> None:
    service, _, _, _, _, _ = setup_service(tmp_path)
    item = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000099")),
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=1,
        payload=payload,
        now=NOW,
    ).start(at=NOW)
    with pytest.raises((ValidationError, ValueError)):
        asyncio.run(service.handle(item))


@pytest.mark.parametrize(
    ("action_enabled", "action", "error"),
    [
        (True, MediaAction.AUDIO_CONVERT, UnsupportedInputError),
        (False, MediaAction.VIDEO_CONVERT, CapabilityDisabledError),
    ],
)
def test_handle_revalidates_action_at_execution_time(
    tmp_path: Path,
    action_enabled: bool,
    action: MediaAction,
    error: type[Exception],
) -> None:
    service, _, _, _, item, _ = setup_service(tmp_path, action_enabled=action_enabled)
    queued = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000099")),
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=1,
        payload={
            "handler": "media",
            "owner_user_id": "42",
            "chat_id": "100",
            "kind": "action",
            "action": action.value,
            "artifact_id": str(item.id),
        },
        now=NOW,
    ).start(at=NOW)
    with pytest.raises(error):
        asyncio.run(service.handle(queued))
