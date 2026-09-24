"""Provider-neutral transcript and timed segment contracts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.time import as_utc

_SHA256 = re.compile(r"[0-9a-f]{64}")
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-[A-Z]{2}|-[0-9]{3})?")


class TranscriptSource(StrEnum):
    SUBTITLES = "subtitles"
    PROVIDER = "provider"


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    id: SegmentId
    index: int
    start_ms: int
    end_ms: int
    text: str
    speaker: str | None = None
    confidence: float | None = None

    def __post_init__(self) -> None:
        text = self.text.strip()
        speaker = None if self.speaker is None else self.speaker.strip()
        if isinstance(self.index, bool) or self.index < 0:
            raise ValidationError("segment index must be a non-negative integer")
        if isinstance(self.start_ms, bool) or self.start_ms < 0:
            raise ValidationError("segment start must be a non-negative integer")
        if isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms:
            raise ValidationError("segment end must follow its start")
        if not text:
            raise ValidationError("segment text must not be empty")
        if self.speaker is not None and not speaker:
            raise ValidationError("segment speaker must not be empty")
        if self.confidence is not None and (
            isinstance(self.confidence, bool)
            or not math.isfinite(self.confidence)
            or not 0 <= self.confidence <= 1
        ):
            raise ValidationError("segment confidence must be between zero and one")
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "speaker", speaker)


@dataclass(frozen=True, slots=True)
class Transcript:
    id: TranscriptId
    operation_id: OperationId
    input_artifact_id: ArtifactId
    owner_user_id: UserId
    input_checksum: str
    cache_key: str
    source: TranscriptSource
    language: str
    provider: str
    model: str
    duration_ms: int
    billed_duration_ms: int
    cost_microunits: int
    created_at: datetime
    segments: tuple[TranscriptSegment, ...]

    def __post_init__(self) -> None:
        language = self.language.strip()
        provider = self.provider.strip()
        model = self.model.strip()
        created_at = as_utc(self.created_at)
        if _SHA256.fullmatch(self.input_checksum) is None:
            raise ValidationError("transcript input checksum must be lowercase SHA-256")
        if _SHA256.fullmatch(self.cache_key) is None:
            raise ValidationError("transcript cache key must be lowercase SHA-256")
        if _LANGUAGE.fullmatch(language) is None:
            raise ValidationError("transcript language must be a supported BCP 47 tag")
        if not provider or not model:
            raise ValidationError("transcript provider and model must not be empty")
        for value, label in (
            (self.duration_ms, "duration"),
            (self.billed_duration_ms, "billed duration"),
            (self.cost_microunits, "cost"),
        ):
            if isinstance(value, bool) or value < 0:
                raise ValidationError(f"transcript {label} must be a non-negative integer")
        if not self.segments:
            raise ValidationError("transcript must contain at least one segment")
        previous_start = -1
        for expected_index, segment in enumerate(self.segments):
            if segment.index != expected_index:
                raise ValidationError("transcript segment indexes must be contiguous")
            if segment.start_ms < previous_start:
                raise ValidationError("transcript segments must be chronological")
            if segment.end_ms > self.duration_ms:
                raise ValidationError("transcript segment exceeds media duration")
            previous_start = segment.start_ms
        object.__setattr__(self, "language", language)
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "segments", tuple(self.segments))

    @property
    def text(self) -> str:
        return "\n".join(segment.text for segment in self.segments)
