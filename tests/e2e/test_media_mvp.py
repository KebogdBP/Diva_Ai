from __future__ import annotations

import asyncio
import shutil
import subprocess
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.durable_media import DurableMediaService
from diva.application.durable_worker import DurableJobWorker
from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.file_workflow import FileIntakeWorkflow
from diva.application.media_actions import MediaAction, MediaActionService, MediaDownloadService
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import DeliveryReceipt, IncomingContent
from diva.core.artifacts import ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.identifiers import UserId
from diva.core.jobs import JobStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.media.ffmpeg import FFmpegAdapter, FFprobeAdapter
from diva.infrastructure.media.ytdlp import YtDlpAdapter
from diva.infrastructure.processes import AsyncioProcessRunner
from diva.infrastructure.resource_limiter import InProcessResourceLimiter
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.infrastructure.storage.mime import MagicMimeDetector
from diva.modules.audio.manifest import audio_capabilities
from diva.modules.audio.service import AudioExtractCommand, AudioService
from diva.modules.video.manifest import video_capabilities
from diva.modules.video.service import VideoDownloadCommand, VideoService

PROJECT_ROOT = Path(__file__).parents[2]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)

pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("ffmpeg", "ffprobe", "diva-ytdlp")),
    reason="media toolchain is not installed",
)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class LocalFileSource:
    def __init__(self, path: Path) -> None:
        self._path = path

    @asynccontextmanager
    async def open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield await asyncio.to_thread(self._path.read_bytes)

        yield IncomingContent(
            self._path.name,
            "video/mp4",
            self._path.stat().st_size,
            chunks(),
        )


class Delivery:
    def __init__(self) -> None:
        self.calls = []

    async def deliver(self, artifact, target):
        self.calls.append((artifact, target))
        return DeliveryReceipt(f"message-{len(self.calls)}", False)


class LocalResolver:
    async def resolve(self, host: str, port: int) -> tuple[str, ...]:
        return ("127.0.0.1",)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return None


def golden_video(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    subprocess.run(  # noqa: S603 - fixed test tool and explicit argv
        [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:r=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=8000",
            "-t",
            "1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-y",
            str(path),
        ],
        check=True,
        timeout=15,
    )


def platform(tmp_path: Path):
    database = tmp_path / "diva.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    store = FilesystemArtifactStore(tmp_path / "artifacts")
    ids = Ids()
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        store,
        MagicMimeDetector(),
        Clock(),
        ids,
    )
    delivery = Delivery()
    capabilities = CapabilityRegistry(
        video_capabilities(enabled=True) + audio_capabilities(enabled=True)
    )
    workflow = MediaWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        delivery,
        InProcessResourceLimiter({ResourceClass.CPU_MEDIA: 1, ResourceClass.NETWORK: 1}),
        capabilities,
        Clock(),
        ids,
    )
    policy = IntakePolicy(
        10 * 1024 * 1024,
        0,
        timedelta(hours=1),
        frozenset({"audio/mpeg", "video/mp4"}),
    )
    return factory, store, intake, delivery, workflow, policy, ids


def test_upload_real_ffmpeg_processing_and_stub_delivery(tmp_path: Path) -> None:
    fixture = tmp_path / "golden.mp4"
    golden_video(fixture)
    factory, store, intake, delivery, media_workflow, policy, ids = platform(tmp_path)
    upload_workflow = FileIntakeWorkflow(lambda: SQLiteUnitOfWork(factory), intake, Clock(), ids)
    uploaded = asyncio.run(
        upload_workflow.execute(
            LocalFileSource(fixture),
            owner_user_id=UserId(42),
            idempotency_key="e2e:upload",
            policy=policy,
        )
    )
    runner = AsyncioProcessRunner()
    audio = AudioService(
        FFprobeAdapter(store, runner),
        FFmpegAdapter(store, runner),
        YtDlpAdapter(runner),
    )

    async def extract(artifact, progress):
        return await audio.extract_from_video(
            AudioExtractCommand(artifact, bitrate_kbps=64), progress=progress
        )

    actions = MediaActionService(
        lambda: SQLiteUnitOfWork(factory),
        media_workflow,
        {MediaAction.AUDIO_EXTRACT: extract},
        policy,
        Clock(),
    )
    processed = asyncio.run(
        actions.execute(
            MediaAction.AUDIO_EXTRACT,
            uploaded.artifact.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="e2e:extract",
        )
    )

    assert not processed.duplicate
    assert len(delivery.calls) == 1
    result = delivery.calls[0][0]
    assert result.role is ArtifactRole.RESULT
    assert result.mime_type == "audio/mpeg"
    assert asyncio.run(store.verify(result))


def test_local_link_real_ytdlp_download_and_stub_delivery(tmp_path: Path) -> None:
    fixture = tmp_path / "golden.mp4"
    golden_video(fixture)
    _factory, store, _, delivery, media_workflow, policy, _ = platform(tmp_path)
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(QuietHandler, directory=str(tmp_path)),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runner = AsyncioProcessRunner()
        video = VideoService(
            FFprobeAdapter(store, runner),
            FFmpegAdapter(store, runner),
            YtDlpAdapter(
                runner,
                resolver=LocalResolver(),
                allowed_private_hosts=frozenset({"127.0.0.1"}),
            ),
        )

        async def download(url, video_height, audio_bitrate_kbps, time_range, progress):
            return video.download(
                VideoDownloadCommand(
                    url,
                    max_bytes=10 * 1024 * 1024,
                    height=video_height or 720,
                    time_range=time_range,
                ),
                progress=progress,
            )

        downloads = MediaDownloadService(media_workflow, {"video": download}, policy)
        result = asyncio.run(
            downloads.execute(
                "video",
                f"http://127.0.0.1:{server.server_port}/{fixture.name}",
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="e2e:link",
            )
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not result.duplicate
    assert len(delivery.calls) == 1
    downloaded = delivery.calls[0][0]
    assert downloaded.mime_type == "video/mp4"
    assert asyncio.run(store.verify(downloaded))


def test_durable_worker_processes_uploaded_video_after_queue_boundary(tmp_path: Path) -> None:
    fixture = tmp_path / "golden.mp4"
    golden_video(fixture)
    factory, store, intake, delivery, media_workflow, policy, ids = platform(tmp_path)
    upload_workflow = FileIntakeWorkflow(lambda: SQLiteUnitOfWork(factory), intake, Clock(), ids)
    uploaded = asyncio.run(
        upload_workflow.execute(
            LocalFileSource(fixture),
            owner_user_id=UserId(42),
            idempotency_key="e2e:durable-upload",
            policy=policy,
        )
    )
    runner = AsyncioProcessRunner()
    audio = AudioService(
        FFprobeAdapter(store, runner),
        FFmpegAdapter(store, runner),
        YtDlpAdapter(runner),
    )

    async def extract(artifact, progress):
        return await audio.extract_from_video(
            AudioExtractCommand(artifact, bitrate_kbps=64), progress=progress
        )

    capabilities = CapabilityRegistry(
        video_capabilities(enabled=True) + audio_capabilities(enabled=True)
    )
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), ids)
    media = DurableMediaService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        media_workflow,
        {MediaAction.AUDIO_EXTRACT: extract},
        {},
        capabilities,
        policy,
        Clock(),
        ids,
    )
    queued = asyncio.run(
        media.enqueue_action(
            MediaAction.AUDIO_EXTRACT,
            uploaded.artifact.id,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="e2e:durable-extract",
        )
    )
    worker = DurableJobWorker(
        jobs,
        {"media": media.handle},
        queue="media_cpu",
        worker_id="e2e-worker",
        claim_policy=ClaimPolicy(
            timedelta(seconds=30),
            1,
            {ResourceClass.CPU_MEDIA: 1},
        ),
        heartbeat_interval_seconds=5,
    )

    assert asyncio.run(worker.run_once())
    with SQLiteUnitOfWork(factory) as unit_of_work:
        durable_jobs = unit_of_work.jobs.list_for_operation(queued.operation_id)
        operation = unit_of_work.operations.get(queued.operation_id)
    assert len(durable_jobs) == 1
    assert durable_jobs[0].status is JobStatus.SUCCEEDED
    assert operation is not None and operation.status.value == "succeeded"
    assert len(delivery.calls) == 1
    assert asyncio.run(store.verify(delivery.calls[0][0]))
