# ruff: noqa: RUF001

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.application.durable_jobs import ClaimPolicy, DurableJobService
from diva.application.file_intake import IntakePolicy
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import ValidationError
from diva.core.identifiers import (
    ArtifactId,
    OperationId,
    SegmentId,
    TranscriptId,
    UserId,
)
from diva.core.operations import OperationStatus
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.intelligence.contracts import RawTranscriptSegment, TranscriptChunk
from diva.intelligence.durable_url import (
    DurableUrlContentService,
    QueuedUrlContent,
    UrlContentAction,
)
from diva.intelligence.exports import TranscriptExporter
from diva.intelligence.transcription import TranscriptionResult
from diva.intelligence.url_content import PlatformComments, PlatformSubtitle
from diva.modules.source.manifest import source_capabilities

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 25, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 500

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Platform:
    def __init__(self, subtitle: PlatformSubtitle | None) -> None:
        self.subtitle = subtitle
        self.subtitle_calls = 0
        self.comment_calls = 0

    async def find_subtitles(self, url, *, preferred_languages=()):
        self.subtitle_calls += 1
        return self.subtitle

    async def fetch_comments(self, url):
        self.comment_calls += 1
        return PlatformComments(b"Alice\nGreat video\n")


class Workflow:
    def __init__(self) -> None:
        self.calls = []

    async def execute(self, source, *, owner_user_id, idempotency_key, policy):
        self.calls.append((source, owner_user_id, idempotency_key, policy))
        kind = ArtifactKind.TEXT if idempotency_key.endswith(":subtitles") else ArtifactKind.AUDIO
        artifact = _artifact(
            ArtifactId(UUID("10000000-0000-4000-8000-000000000001")),
            OperationId(UUID("20000000-0000-4000-8000-000000000001")),
            kind,
            ArtifactRole.INPUT,
        )
        return SimpleNamespace(artifact=artifact)


class Transcription:
    def __init__(self, factory) -> None:
        self.factory = factory
        self.subtitle_calls = []
        self.provider_calls = []

    def _result(self, transcript: Transcript) -> TranscriptionResult:
        with SQLiteUnitOfWork(self.factory) as unit_of_work:
            unit_of_work.transcripts.add(transcript)
            unit_of_work.commit()
        return TranscriptionResult(transcript, False)

    async def create_from_subtitles(
        self,
        artifact_id,
        subtitle,
        *,
        source_id,
        operation_id,
        owner_user_id,
        preferred_languages=(),
    ):
        self.subtitle_calls.append((artifact_id, subtitle, source_id, preferred_languages))
        return self._result(
            _transcript(operation_id, artifact_id, owner_user_id, TranscriptSource.SUBTITLES)
        )

    async def create(
        self,
        artifact_id,
        *,
        operation_id,
        owner_user_id,
        request,
        preferred_languages=(),
    ):
        self.provider_calls.append((artifact_id, request, preferred_languages))
        return self._result(
            _transcript(operation_id, artifact_id, owner_user_id, TranscriptSource.PROVIDER)
        )


class Intake:
    def __init__(self, factory) -> None:
        self.factory = factory
        self.contents = []
        self.counter = 10

    async def ingest(self, source, *, operation_id, owner_user_id, policy, role):
        async with source.open() as incoming:
            content = b"".join([part async for part in incoming.chunks])
        self.contents.append((incoming.filename, content))
        self.counter += 1
        artifact = _artifact(
            ArtifactId(UUID(f"30000000-0000-4000-8000-{self.counter:012d}")),
            operation_id,
            ArtifactKind.TEXT,
            role,
            owner_user_id=owner_user_id,
        )
        artifact = replace(artifact, filename=incoming.filename)
        with SQLiteUnitOfWork(self.factory) as unit_of_work:
            unit_of_work.artifacts.add(artifact)
            unit_of_work.commit()
        return artifact


class Delivery:
    def __init__(self) -> None:
        self.items = []

    async def deliver(self, artifact, target):
        self.items.append((artifact, target))
        return SimpleNamespace(external_id="sent", used_temporary_link=False)


class ReadyNotifier:
    def __init__(self) -> None:
        self.transcripts = []
        self.comments = []

    async def transcript_ready(self, chat_id, transcript_id):
        self.transcripts.append((chat_id, transcript_id))

    async def comments_ready(self, chat_id, artifact_id, *, translated):
        self.comments.append((chat_id, artifact_id, translated))


class Translator:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = []
        self.fail = fail

    async def translate(self, comments):
        self.calls.append(comments)
        if self.fail:
            raise ValidationError("invalid AI response")
        return PlatformComments("Alice\nОтличное видео\n".encode(), "comments-ru.txt")


class AudioSource:
    def open(self):  # pragma: no cover - the fake workflow does not consume it
        raise AssertionError


def _artifact(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    kind: ArtifactKind,
    role: ArtifactRole,
    *,
    owner_user_id: UserId = UserId(42),
) -> Artifact:
    return Artifact(
        artifact_id,
        operation_id,
        owner_user_id,
        kind,
        role,
        f"workspaces/42/{operation_id}/artifacts/{artifact_id}",
        "input.srt" if kind is ArtifactKind.TEXT else "audio.mp3",
        "text/plain" if kind is ArtifactKind.TEXT else "audio/mpeg",
        100,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


def _transcript(
    operation_id: OperationId,
    artifact_id: ArtifactId,
    owner_user_id: UserId,
    source: TranscriptSource,
) -> Transcript:
    return Transcript(
        TranscriptId(UUID("40000000-0000-4000-8000-000000000001")),
        operation_id,
        artifact_id,
        owner_user_id,
        "a" * 64,
        "b" * 64,
        source,
        "ru",
        "yt-dlp" if source is TranscriptSource.SUBTITLES else "groq",
        "source" if source is TranscriptSource.SUBTITLES else "whisper",
        1_000,
        0,
        0,
        NOW,
        (
            TranscriptSegment(
                SegmentId(UUID("50000000-0000-4000-8000-000000000001")),
                0,
                0,
                1_000,
                "Привет",
            ),
        ),
    )


def _subtitle() -> PlatformSubtitle:
    return PlatformSubtitle(
        TranscriptChunk(
            0,
            1_000,
            "ru",
            (RawTranscriptSegment(0, 1_000, "Привет"),),
        ),
        "1\n00:00:00,000 --> 00:00:01,000\nПривет\n".encode(),
        "subtitles-ru.srt",
        "yt-dlp-manual",
    )


def _setup(
    tmp_path: Path,
    subtitle: PlatformSubtitle | None,
    *,
    translator: Translator | None = None,
):
    database = tmp_path / "url-content.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    ids = Ids()
    jobs = DurableJobService(lambda: SQLiteUnitOfWork(factory), Clock(), ids)
    platform = Platform(subtitle)
    workflow = Workflow()
    transcription = Transcription(factory)
    intake = Intake(factory)
    delivery = Delivery()
    notifier = ReadyNotifier()
    audio_calls = []

    def audio_source(url: str):
        audio_calls.append(url)
        return AudioSource()

    policy = IntakePolicy(10_000_000, 0, timedelta(hours=1), frozenset({"text/plain"}))
    service = DurableUrlContentService(
        lambda: SQLiteUnitOfWork(factory),
        jobs,
        platform,
        workflow,  # type: ignore[arg-type]
        policy,
        audio_source,
        transcription,  # type: ignore[arg-type]
        TranscriptExporter(),
        intake,  # type: ignore[arg-type]
        delivery,  # type: ignore[arg-type]
        CapabilityRegistry(
            source_capabilities(
                transcription_enabled=True,
                comments_enabled=True,
                comments_translation_enabled=translator is not None,
            )
        ),
        policy,
        Clock(),
        ids,
        model="whisper-large-v3",
        comments_translator=translator,
        ready_notifier=notifier,
    )
    return (
        factory,
        jobs,
        QueuedUrlContent(service),
        service,
        platform,
        workflow,
        transcription,
        intake,
        delivery,
        audio_calls,
        notifier,
    )


def _run_action(
    tmp_path: Path,
    action: UrlContentAction,
    subtitle: PlatformSubtitle | None,
    *,
    translator: Translator | None = None,
):
    setup = _setup(tmp_path, subtitle, translator=translator)
    factory, jobs, gateway, service, *_ = setup
    result = asyncio.run(
        gateway.execute(
            action,
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key=f"telegram:100:1:source:{action.value}",
        )
    )
    uses_external_ai = action is UrlContentAction.TRANSCRIPT or translator is not None
    lease = jobs.claim(
        "external_ai" if uses_external_ai else "network",
        "worker-1",
        ClaimPolicy(
            timedelta(minutes=1),
            1,
            {
                ResourceClass.EXTERNAL_AI: 1,
                ResourceClass.NETWORK: 1,
            },
        ),
    )
    assert lease is not None
    assert lease.job.max_attempts == (5 if action is UrlContentAction.COMMENTS else 3)
    asyncio.run(service.handle(lease.job))
    jobs.succeed(lease)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(result.operation_id)
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED
    return setup


def test_url_transcript_uses_platform_subtitles_before_stt(tmp_path: Path) -> None:
    setup = _run_action(tmp_path, UrlContentAction.TRANSCRIPT, _subtitle())
    _, _, _, _, platform, workflow, transcription, intake, delivery, audio_calls, notifier = setup

    assert platform.subtitle_calls == 1
    assert len(transcription.subtitle_calls) == 1
    assert not transcription.provider_calls and not audio_calls
    assert workflow.calls[0][2].endswith(":subtitles")
    assert intake.contents[0][0].startswith("transcript-")
    assert "Привет" in intake.contents[0][1].decode()
    assert len(delivery.items) == 1
    assert notifier.transcripts == [
        (100, TranscriptId(UUID("40000000-0000-4000-8000-000000000001")))
    ]
    assert not notifier.comments


def test_url_transcript_downloads_audio_only_when_subtitles_are_absent(tmp_path: Path) -> None:
    setup = _run_action(tmp_path, UrlContentAction.TRANSCRIPT, None)
    _, _, _, _, platform, workflow, transcription, _, _, audio_calls, notifier = setup

    assert platform.subtitle_calls == 1
    assert not transcription.subtitle_calls and len(transcription.provider_calls) == 1
    assert audio_calls == ["https://example.com/video"]
    assert workflow.calls[0][2].endswith(":audio")
    assert len(notifier.transcripts) == 1


def test_url_comments_are_a_separate_bounded_result(tmp_path: Path) -> None:
    setup = _run_action(tmp_path, UrlContentAction.COMMENTS, None)
    _, _, _, _, platform, workflow, transcription, intake, delivery, audio_calls, notifier = setup

    assert platform.comment_calls == 1
    assert not workflow.calls and not transcription.provider_calls and not audio_calls
    assert intake.contents == [("comments.txt", b"Alice\nGreat video\n")]
    assert len(delivery.items) == 1
    assert notifier.comments == [(100, delivery.items[0][0].id, False)]
    assert not notifier.transcripts


def test_url_comments_are_translated_before_delivery(tmp_path: Path) -> None:
    translator = Translator()
    setup = _run_action(
        tmp_path,
        UrlContentAction.COMMENTS,
        None,
        translator=translator,
    )
    *_, intake, delivery, _, notifier = setup[0:11]

    assert len(translator.calls) == 1
    assert intake.contents == [("comments-ru.txt", "Alice\nОтличное видео\n".encode())]
    assert notifier.comments == [(100, delivery.items[0][0].id, True)]


def test_url_comments_fall_back_to_original_when_translation_fails(tmp_path: Path) -> None:
    translator = Translator(fail=True)
    setup = _run_action(
        tmp_path,
        UrlContentAction.COMMENTS,
        None,
        translator=translator,
    )
    intake = setup[7]
    notifier = setup[10]

    assert intake.contents == [("comments.txt", b"Alice\nGreat video\n")]
    assert notifier.comments[0][2] is False


def test_url_content_rejects_disabled_action_and_zero_chat(tmp_path: Path) -> None:
    _, _, gateway, _, *_ = _setup(tmp_path, None)
    with pytest.raises(ValidationError):
        asyncio.run(
            gateway.execute(
                UrlContentAction.COMMENTS,
                "https://example.com/video",
                owner_user_id=UserId(42),
                chat_id=0,
                idempotency_key="bad",
            )
        )
