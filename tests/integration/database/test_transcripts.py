"""SQLite transcript repository persistence and cache behavior."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import ConflictError
from diva.core.identifiers import (
    ArtifactId,
    OperationId,
    SegmentId,
    TranscriptId,
    UserId,
)
from diva.core.operations import Operation
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 13, tzinfo=UTC)


def setup(tmp_path: Path):
    database = tmp_path / "transcripts.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    operation = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        owner_user_id=UserId(42),
        capability_id="transcript.create",
        idempotency_key="transcript:1",
        now=NOW,
    )
    artifact = Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        operation.id,
        UserId(42),
        ArtifactKind.AUDIO,
        ArtifactRole.INPUT,
        f"workspaces/42/{operation.id}/artifacts/input.mp3",
        "input.mp3",
        "audio/mpeg",
        100,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.artifacts.add(artifact)
        unit_of_work.commit()
    return factory, operation, artifact


def make_transcript(operation: Operation, artifact: Artifact, *, suffix: int = 1) -> Transcript:
    return Transcript(
        TranscriptId(UUID(f"50000000-0000-4000-8000-{suffix:012d}")),
        operation.id,
        artifact.id,
        artifact.owner_user_id,
        artifact.checksum,
        f"{suffix:x}" * 64,
        TranscriptSource.PROVIDER,
        "ru",
        "fake",
        "model-v1",
        2_000,
        2_000,
        25,
        NOW + timedelta(seconds=suffix),
        (
            TranscriptSegment(
                SegmentId(UUID(f"40000000-0000-4000-8000-{suffix:012d}")),
                0,
                0,
                1_000,
                f"segment {suffix}",
                "speaker",
                0.9,
            ),
        ),
    )


def test_transcript_survives_restart_and_is_found_by_cache_and_input(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path)
    first = make_transcript(operation, artifact, suffix=1)
    second = make_transcript(operation, artifact, suffix=2)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.transcripts.get(first.id) is None
        assert unit_of_work.transcripts.get_by_cache_key(first.cache_key) is None
        unit_of_work.transcripts.add(first)
        unit_of_work.transcripts.add(second)
        unit_of_work.commit()

    with SQLiteUnitOfWork(factory) as restarted:
        restored = restarted.transcripts.get(first.id)
        cached = restarted.transcripts.get_by_cache_key(first.cache_key)
        listed = restarted.transcripts.list_for_input(artifact.id)
    assert restored == first
    assert cached == first
    assert listed == [first, second]


def test_transcript_is_found_by_source_operation(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path)
    transcript = make_transcript(operation, artifact)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.transcripts.get_for_operation(operation.id) is None
        unit_of_work.transcripts.add(transcript)
        unit_of_work.commit()

    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.transcripts.get_for_operation(operation.id) == transcript


def test_transcript_survives_source_artifact_cleanup(tmp_path: Path) -> None:
    factory, operation, artifact = setup(tmp_path)
    transcript = make_transcript(operation, artifact)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.transcripts.add(transcript)
        unit_of_work.commit()
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.artifacts.delete(artifact.id, artifact.owner_user_id)
        unit_of_work.commit()

    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.transcripts.get(transcript.id) == transcript


@pytest.mark.parametrize("duplicate", ["id", "cache", "segment"])
def test_transcript_constraints_are_atomic(tmp_path: Path, duplicate: str) -> None:
    factory, operation, artifact = setup(tmp_path)
    first = make_transcript(operation, artifact)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.transcripts.add(first)
        unit_of_work.commit()

    second = make_transcript(operation, artifact, suffix=2)
    if duplicate == "id":
        second = Transcript(
            first.id,
            second.operation_id,
            second.input_artifact_id,
            second.owner_user_id,
            second.input_checksum,
            second.cache_key,
            second.source,
            second.language,
            second.provider,
            second.model,
            second.duration_ms,
            second.billed_duration_ms,
            second.cost_microunits,
            second.created_at,
            second.segments,
        )
    elif duplicate == "cache":
        second = Transcript(
            second.id,
            second.operation_id,
            second.input_artifact_id,
            second.owner_user_id,
            second.input_checksum,
            first.cache_key,
            second.source,
            second.language,
            second.provider,
            second.model,
            second.duration_ms,
            second.billed_duration_ms,
            second.cost_microunits,
            second.created_at,
            second.segments,
        )
    else:
        duplicate_segment = TranscriptSegment(
            first.segments[0].id,
            0,
            0,
            1_000,
            "other",
        )
        second = Transcript(
            second.id,
            second.operation_id,
            second.input_artifact_id,
            second.owner_user_id,
            second.input_checksum,
            second.cache_key,
            second.source,
            second.language,
            second.provider,
            second.model,
            second.duration_ms,
            second.billed_duration_ms,
            second.cost_microunits,
            second.created_at,
            (duplicate_segment,),
        )
    with pytest.raises(ConflictError), SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.transcripts.add(second)
        unit_of_work.commit()
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.transcripts.list_for_input(artifact.id) == [first]
