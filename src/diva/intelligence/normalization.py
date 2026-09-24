"""Deterministic transcript chunk normalization and cache keys."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from diva.core.errors import ValidationError
from diva.core.identifiers import SegmentId, UuidFactory
from diva.core.transcripts import TranscriptSegment
from diva.intelligence.contracts import TranscriptChunk, TranscriptionRequest


@dataclass(frozen=True, slots=True)
class NormalizedTranscript:
    language: str
    duration_ms: int
    billed_duration_ms: int
    cost_microunits: int
    segments: tuple[TranscriptSegment, ...]


def transcript_cache_key(
    input_checksum: str,
    *,
    provider_id: str,
    request: TranscriptionRequest,
    preferred_languages: tuple[str, ...],
) -> str:
    if len(input_checksum) != 64 or any(
        character not in "0123456789abcdef" for character in input_checksum
    ):
        raise ValidationError("transcript cache input must be lowercase SHA-256")
    normalized_provider = provider_id.strip()
    if not normalized_provider:
        raise ValidationError("transcript cache provider must not be empty")
    payload = json.dumps(
        {
            "diarization": request.diarization,
            "input_checksum": input_checksum,
            "language": request.language,
            "model": request.model.strip(),
            "preferred_languages": list(preferred_languages),
            "provider": normalized_provider,
            "version": 1,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def normalize_chunks(
    chunks: tuple[TranscriptChunk, ...],
    uuid_factory: UuidFactory,
    *,
    requested_language: str | None = None,
) -> NormalizedTranscript:
    if not chunks:
        raise ValidationError("transcription returned no chunks")
    normalized_language = None if requested_language is None else requested_language.strip()
    if requested_language is not None and not normalized_language:
        raise ValidationError("requested transcript language must not be empty")

    raw: list[tuple[int, int, str, str | None, float | None]] = []
    languages: set[str] = set()
    duration_ms = 0
    billed_duration_ms = 0
    cost_microunits = 0
    for chunk in chunks:
        language = chunk.language.strip()
        languages.add(language)
        duration_ms = max(duration_ms, chunk.offset_ms + chunk.duration_ms)
        billed_duration_ms += chunk.billed_duration_ms
        cost_microunits += chunk.cost_microunits
        for segment in chunk.segments:
            if (
                isinstance(segment.start_ms, bool)
                or isinstance(segment.end_ms, bool)
                or segment.start_ms < 0
                or segment.end_ms <= segment.start_ms
                or segment.end_ms > chunk.duration_ms
            ):
                raise ValidationError("provider segment is outside its chunk")
            text = segment.text.strip()
            if not text:
                continue
            raw.append(
                (
                    chunk.offset_ms + segment.start_ms,
                    chunk.offset_ms + segment.end_ms,
                    text,
                    segment.speaker,
                    segment.confidence,
                )
            )
    if not raw:
        raise ValidationError("transcription returned no text")

    unique = sorted(set(raw), key=lambda item: (item[0], item[1], item[2]))
    segments = tuple(
        TranscriptSegment(
            SegmentId.new(uuid_factory),
            index,
            start,
            end,
            text,
            speaker,
            confidence,
        )
        for index, (start, end, text, speaker, confidence) in enumerate(unique)
    )
    language = normalized_language or (next(iter(languages)) if len(languages) == 1 else "mul")
    return NormalizedTranscript(
        language,
        duration_ms,
        billed_duration_ms,
        cost_microunits,
        segments,
    )
