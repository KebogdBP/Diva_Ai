from __future__ import annotations

import pytest

from diva.core.errors import ValidationError
from diva.intelligence.contracts import (
    RawTranscriptSegment,
    TranscriptChunk,
    TranscriptionRequest,
)


@pytest.mark.parametrize(
    "values",
    [
        (-1, 1_000, "ru", (RawTranscriptSegment(0, 1, "text"),), 0, 0),
        (True, 1_000, "ru", (RawTranscriptSegment(0, 1, "text"),), 0, 0),
        (0, 0, "ru", (RawTranscriptSegment(0, 1, "text"),), 0, 0),
        (0, True, "ru", (RawTranscriptSegment(0, 1, "text"),), 0, 0),
        (0, 1_000, " ", (RawTranscriptSegment(0, 1, "text"),), 0, 0),
        (0, 1_000, "ru", (), 0, 0),
        (0, 1_000, "ru", (RawTranscriptSegment(0, 1, "text"),), -1, 0),
        (0, 1_000, "ru", (RawTranscriptSegment(0, 1, "text"),), 0, True),
    ],
)
def test_chunk_validates_envelope(values: tuple[object, ...]) -> None:
    with pytest.raises(ValidationError):
        TranscriptChunk(*values)


@pytest.mark.parametrize(
    "build",
    [
        TranscriptionRequest,
        lambda: TranscriptionRequest(" "),
        lambda: TranscriptionRequest("x", " "),
    ],
)
def test_request_rejects_missing_values(build) -> None:
    with pytest.raises((TypeError, ValidationError)):
        build()
