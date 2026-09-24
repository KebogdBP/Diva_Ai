from __future__ import annotations

from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.intelligence.contracts import (
    RawTranscriptSegment,
    TranscriptChunk,
    TranscriptionRequest,
)
from diva.intelligence.normalization import normalize_chunks, transcript_cache_key


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"40000000-0000-4000-8000-{self.value:012d}")


def raw(start: int, end: int, text: str = "text") -> RawTranscriptSegment:
    return RawTranscriptSegment(start, end, text, "speaker", 0.9)


def chunk(
    *,
    offset: int = 0,
    duration: int = 1_000,
    language: str = "ru",
    segments: tuple[RawTranscriptSegment, ...] = (RawTranscriptSegment(0, 500, "text"),),
) -> TranscriptChunk:
    return TranscriptChunk(offset, duration, language, segments, duration, 10)


def test_cache_key_is_stable_and_parameter_sensitive() -> None:
    request = TranscriptionRequest("model-v1", "ru", True)
    first = transcript_cache_key(
        "a" * 64,
        provider_id=" provider ",
        request=request,
        preferred_languages=("ru", "en"),
    )
    same = transcript_cache_key(
        "a" * 64,
        provider_id="provider",
        request=request,
        preferred_languages=("ru", "en"),
    )
    changed = transcript_cache_key(
        "a" * 64,
        provider_id="provider",
        request=TranscriptionRequest("model-v2", "ru", True),
        preferred_languages=("ru", "en"),
    )
    assert first == same
    assert first != changed
    assert len(first) == 64


@pytest.mark.parametrize("checksum", ["bad", "A" * 64])
def test_cache_key_rejects_invalid_checksum(checksum: str) -> None:
    with pytest.raises(ValidationError):
        transcript_cache_key(
            checksum,
            provider_id="provider",
            request=TranscriptionRequest("model"),
            preferred_languages=(),
        )


def test_cache_key_rejects_empty_provider() -> None:
    with pytest.raises(ValidationError):
        transcript_cache_key(
            "a" * 64,
            provider_id=" ",
            request=TranscriptionRequest("model"),
            preferred_languages=(),
        )


def test_normalize_chunks_offsets_sorts_deduplicates_and_accounts_usage() -> None:
    duplicate = raw(0, 500, " same ")
    result = normalize_chunks(
        (
            chunk(offset=1_000, language="en", segments=(raw(0, 500, "later"),)),
            chunk(language="ru", segments=(duplicate, duplicate, raw(500, 900, " "))),
        ),
        Ids(),
    )
    assert result.language == "mul"
    assert result.duration_ms == 2_000
    assert result.billed_duration_ms == 2_000
    assert result.cost_microunits == 20
    assert [(item.index, item.start_ms, item.text) for item in result.segments] == [
        (0, 0, "same"),
        (1, 1_000, "later"),
    ]


def test_requested_language_overrides_chunk_detection() -> None:
    result = normalize_chunks((chunk(language="en"),), Ids(), requested_language=" ru ")
    assert result.language == "ru"


@pytest.mark.parametrize(
    "chunks",
    [
        (),
        (chunk(segments=(raw(-1, 10),)),),
        (chunk(segments=(raw(10, 10),)),),
        (chunk(segments=(raw(0, 1_001),)),),
        (chunk(segments=(raw(True, 10),)),),
        (chunk(segments=(raw(0, True),)),),
        (chunk(segments=(raw(0, 10, " "),)),),
    ],
)
def test_normalize_chunks_rejects_empty_or_invalid_results(
    chunks: tuple[TranscriptChunk, ...],
) -> None:
    with pytest.raises(ValidationError):
        normalize_chunks(chunks, Ids())


def test_normalize_chunks_rejects_empty_requested_language() -> None:
    with pytest.raises(ValidationError):
        normalize_chunks((chunk(),), Ids(), requested_language=" ")
