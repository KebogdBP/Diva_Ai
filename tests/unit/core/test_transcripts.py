from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource

NOW = datetime(2026, 9, 24, 13, tzinfo=UTC)


def segment(index: int = 0, *, start: int = 0, end: int = 1_000) -> TranscriptSegment:
    return TranscriptSegment(
        SegmentId(UUID(f"40000000-0000-4000-8000-{index + 1:012d}")),
        index,
        start,
        end,
        "  Segment text  ",
        "  SPEAKER_00  ",
        0.95,
    )


def transcript(*, segments: tuple[TranscriptSegment, ...] | None = None, **overrides) -> Transcript:
    values = {
        "id": TranscriptId(UUID("50000000-0000-4000-8000-000000000001")),
        "operation_id": OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        "input_artifact_id": ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        "owner_user_id": UserId(42),
        "input_checksum": "a" * 64,
        "cache_key": "b" * 64,
        "source": TranscriptSource.PROVIDER,
        "language": "ru",
        "provider": "fake",
        "model": "evaluation-v1",
        "duration_ms": 2_000,
        "billed_duration_ms": 2_000,
        "cost_microunits": 15,
        "created_at": NOW,
        "segments": (segment(),) if segments is None else segments,
    }
    values.update(overrides)
    return Transcript(**values)


def test_segment_and_transcript_normalize_values() -> None:
    item = transcript()
    assert item.segments[0].text == "Segment text"
    assert item.segments[0].speaker == "SPEAKER_00"
    assert item.text == "Segment text"


@pytest.mark.parametrize(
    "overrides",
    [
        {"index": -1},
        {"index": True},
        {"start_ms": -1},
        {"start_ms": True},
        {"end_ms": 0},
        {"end_ms": True},
        {"text": " "},
        {"speaker": " "},
        {"confidence": -0.1},
        {"confidence": 1.1},
        {"confidence": float("nan")},
        {"confidence": True},
    ],
)
def test_segment_rejects_invalid_values(overrides: dict[str, object]) -> None:
    values = {
        "id": SegmentId(UUID("40000000-0000-4000-8000-000000000001")),
        "index": 0,
        "start_ms": 0,
        "end_ms": 1_000,
        "text": "text",
        "speaker": None,
        "confidence": None,
    }
    values.update(overrides)
    with pytest.raises(ValidationError):
        TranscriptSegment(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"input_checksum": "A" * 64},
        {"cache_key": "bad"},
        {"language": "russian"},
        {"provider": " "},
        {"model": " "},
        {"duration_ms": -1},
        {"duration_ms": True},
        {"billed_duration_ms": -1},
        {"cost_microunits": -1},
        {"segments": ()},
        {"segments": (segment(1),)},
        {"segments": (segment(0, start=1_000, end=1_500), segment(1, start=0, end=500))},
        {"segments": (segment(0, end=2_001),)},
    ],
)
def test_transcript_rejects_invalid_values(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        transcript(**overrides)


def test_transcript_accepts_bcp47_and_equal_segment_starts() -> None:
    item = transcript(
        language="en-US",
        segments=(segment(0, end=1_000), segment(1, end=1_500)),
    )
    assert item.language == "en-US"
    assert item.text == "Segment text\nSegment text"
