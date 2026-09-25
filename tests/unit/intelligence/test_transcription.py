from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import ConflictError, ForbiddenError, NotFoundError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, TranscriptId, UserId
from diva.core.operations import Operation
from diva.core.transcripts import TranscriptSource
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.intelligence.contracts import (
    PreparedAudio,
    RawTranscriptSegment,
    TranscriptChunk,
    TranscriptionRequest,
)
from diva.intelligence.transcription import TranscriptionService

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 13, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 100

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Subtitle:
    source_id = "embedded"

    def __init__(self, result=None) -> None:
        self.result = result
        self.calls = 0

    async def find(self, artifact, *, preferred_languages):
        self.calls += 1
        return self.result


class Preparer:
    def __init__(self, prepared: tuple[PreparedAudio, ...]) -> None:
        self.prepared = prepared
        self.calls = 0

    def open(self, artifact):
        return self._open()

    @asynccontextmanager
    async def _open(self):
        self.calls += 1
        yield self.prepared


class Provider:
    provider_id = "fake-provider"

    def __init__(self, chunks) -> None:
        self.chunks = chunks
        self.calls = 0
        self.audio = []

    async def transcribe(self, audio, request):
        self.calls += 1
        self.audio.append(audio)
        return self.chunks


def candidate(language: str = "ru") -> TranscriptChunk:
    return TranscriptChunk(
        0,
        2_000,
        language,
        (RawTranscriptSegment(0, 1_000, "hello", "speaker", 0.9),),
        2_000,
        25,
    )


def prepared_audio() -> tuple[PreparedAudio, ...]:
    return (PreparedAudio("audio.mp3", "audio/mpeg", BytesIO(b"audio"), 0, 2_000),)


def setup(tmp_path: Path, *, kind: ArtifactKind = ArtifactKind.VIDEO):
    database = tmp_path / "transcription.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    source_operation = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="file.intake",
        idempotency_key="input:1",
        now=NOW,
    )
    operation = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000002")),
        owner_user_id=UserId(42),
        capability_id="transcript.create",
        idempotency_key="transcript:1",
        now=NOW,
    )
    artifact = Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        source_operation.id,
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        f"workspaces/42/{source_operation.id}/artifacts/input.bin",
        "subtitles.srt" if kind is ArtifactKind.TEXT else "input.bin",
        {
            ArtifactKind.VIDEO: "video/mp4",
            ArtifactKind.AUDIO: "audio/mpeg",
            ArtifactKind.TEXT: "text/plain",
        }.get(kind, "application/octet-stream"),
        100,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(source_operation)
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.artifacts.add(artifact)
        unit_of_work.commit()
    return factory, operation, artifact


def test_subtitles_have_priority_and_result_is_cached(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path)
    subtitle = Subtitle(candidate())
    preparer = Preparer(prepared_audio())
    provider = Provider((candidate(),))
    service = TranscriptionService(
        lambda: SQLiteUnitOfWork(factory),
        subtitle_sources=(subtitle,),
        audio_preparer=preparer,
        provider=provider,
        clock=Clock(),
        uuid_factory=Ids(),
    )
    first = asyncio.run(
        service.create(
            artifact.id,
            operation_id=operation.id,
            owner_user_id=UserId(42),
            request=TranscriptionRequest("model-v1"),
            preferred_languages=("ru",),
        )
    )
    second = asyncio.run(
        service.create(
            artifact.id,
            operation_id=operation.id,
            owner_user_id=UserId(42),
            request=TranscriptionRequest("model-v1"),
            preferred_languages=("ru",),
        )
    )
    assert first.transcript.source is TranscriptSource.SUBTITLES
    assert not first.cached and second.cached
    assert first.transcript == second.transcript
    assert subtitle.calls == 1 and preparer.calls == 0 and provider.calls == 0


@pytest.mark.parametrize("kind", [ArtifactKind.VIDEO, ArtifactKind.AUDIO])
def test_provider_fallback_prepares_audio_and_video(tmp_path: Path, kind: ArtifactKind) -> None:
    factory, operation, artifact = setup(tmp_path, kind=kind)
    subtitle = Subtitle()
    preparer = Preparer(prepared_audio())
    provider = Provider((candidate("en"),))
    service = TranscriptionService(
        lambda: SQLiteUnitOfWork(factory), (subtitle,), preparer, provider, Clock(), Ids()
    )
    result = asyncio.run(
        service.create(
            artifact.id,
            operation_id=operation.id,
            owner_user_id=UserId(42),
            request=TranscriptionRequest("model-v1", "en"),
        )
    )
    assert result.transcript.source is TranscriptSource.PROVIDER
    assert result.transcript.billed_duration_ms == 2_000
    assert result.transcript.cost_microunits == 25
    assert preparer.calls == 1 and provider.calls == 1


def test_extracted_platform_subtitles_skip_audio_provider(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path, kind=ArtifactKind.TEXT)
    preparer = Preparer(prepared_audio())
    provider = Provider((candidate(),))
    service = TranscriptionService(
        lambda: SQLiteUnitOfWork(factory), (), preparer, provider, Clock(), Ids()
    )

    first = asyncio.run(
        service.create_from_subtitles(
            artifact.id,
            candidate("ru"),
            source_id="yt-dlp-manual",
            operation_id=operation.id,
            owner_user_id=UserId(42),
            preferred_languages=("ru", "en"),
        )
    )
    second = asyncio.run(
        service.create_from_subtitles(
            artifact.id,
            candidate("ru"),
            source_id="yt-dlp-manual",
            operation_id=operation.id,
            owner_user_id=UserId(42),
            preferred_languages=("ru", "en"),
        )
    )

    assert first.transcript.source is TranscriptSource.SUBTITLES
    assert first.transcript.provider == "yt-dlp-manual"
    assert not first.cached and second.cached
    assert preparer.calls == 0 and provider.calls == 0


@pytest.mark.parametrize("case", ["missing-artifact", "missing-operation", "foreign", "kind"])
def test_transcription_validates_owned_inputs(tmp_path: Path, case: str) -> None:
    factory, operation, artifact = setup(
        tmp_path, kind=ArtifactKind.IMAGE if case == "kind" else ArtifactKind.AUDIO
    )
    service = TranscriptionService(
        lambda: SQLiteUnitOfWork(factory),
        (),
        Preparer(prepared_audio()),
        Provider((candidate(),)),
        Clock(),
        Ids(),
    )
    artifact_id = artifact.id
    operation_id = operation.id
    owner = UserId(42)
    error = NotFoundError
    if case == "missing-artifact":
        artifact_id = ArtifactId(UUID("30000000-0000-4000-8000-999999999999"))
    elif case == "missing-operation":
        operation_id = OperationId(UUID("00000000-0000-4000-8000-999999999999"))
    elif case == "foreign":
        owner = UserId(99)
        error = ForbiddenError
    elif case == "kind":
        error = UnsupportedInputError
    with pytest.raises(error):
        asyncio.run(
            service.create(
                artifact_id,
                operation_id=operation_id,
                owner_user_id=owner,
                request=TranscriptionRequest("model"),
            )
        )


def test_persist_resolves_cache_race_but_preserves_unrelated_conflict(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path, kind=ArtifactKind.AUDIO)
    service = TranscriptionService(
        lambda: SQLiteUnitOfWork(factory),
        (Subtitle(candidate()),),
        Preparer(prepared_audio()),
        Provider((candidate(),)),
        Clock(),
        Ids(),
    )
    first = asyncio.run(
        service.create(
            artifact.id,
            operation_id=operation.id,
            owner_user_id=UserId(42),
            request=TranscriptionRequest("model"),
        )
    ).transcript
    racing = replace(
        first,
        id=TranscriptId(UUID("50000000-0000-4000-8000-000000000099")),
    )
    assert service._persist(racing) == first

    unrelated = replace(first, cache_key="c" * 64)
    with pytest.raises(ConflictError):
        service._persist(unrelated)
