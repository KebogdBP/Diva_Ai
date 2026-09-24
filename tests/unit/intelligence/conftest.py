from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource


@pytest.fixture
def transcript_factory():
    def build(*, texts: tuple[str, ...] = ("alpha", "beta", "gamma")) -> Transcript:
        segments = tuple(
            TranscriptSegment(
                SegmentId(UUID(f"40000000-0000-4000-8000-{index + 1:012d}")),
                index,
                index * 1_000,
                (index + 1) * 1_000,
                text,
            )
            for index, text in enumerate(texts)
        )
        return Transcript(
            TranscriptId(UUID("50000000-0000-4000-8000-000000000001")),
            OperationId(UUID("10000000-0000-4000-8000-000000000001")),
            ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
            UserId(42),
            "a" * 64,
            "b" * 64,
            TranscriptSource.PROVIDER,
            "ru",
            "fake",
            "model",
            len(segments) * 1_000,
            len(segments) * 1_000,
            10,
            datetime(2026, 9, 24, tzinfo=UTC),
            segments,
        )

    return build
