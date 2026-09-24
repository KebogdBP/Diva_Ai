"""Narrow subtitle and transcription provider contracts."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import BinaryIO, Protocol

from diva.core.artifacts import Artifact
from diva.core.errors import ValidationError


@dataclass(frozen=True, slots=True)
class RawTranscriptSegment:
    start_ms: int
    end_ms: int
    text: str
    speaker: str | None = None
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class TranscriptChunk:
    offset_ms: int
    duration_ms: int
    language: str
    segments: tuple[RawTranscriptSegment, ...]
    billed_duration_ms: int = 0
    cost_microunits: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.offset_ms, bool) or self.offset_ms < 0:
            raise ValidationError("transcript chunk offset must be a non-negative integer")
        if isinstance(self.duration_ms, bool) or self.duration_ms <= 0:
            raise ValidationError("transcript chunk duration must be a positive integer")
        if not self.language.strip():
            raise ValidationError("transcript chunk language must not be empty")
        if not self.segments:
            raise ValidationError("transcript chunk must contain segments")
        if any(
            isinstance(value, bool) or value < 0
            for value in (self.billed_duration_ms, self.cost_microunits)
        ):
            raise ValidationError("transcript chunk usage must be non-negative")


@dataclass(frozen=True, slots=True)
class TranscriptionRequest:
    model: str
    language: str | None = None
    diarization: bool = False

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValidationError("transcription model must not be empty")
        if self.language is not None and not self.language.strip():
            raise ValidationError("transcription language must not be empty")


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    """Seekable audio chunk kept alive by the preparer's context manager."""

    filename: str
    mime_type: str
    content: BinaryIO
    offset_ms: int
    duration_ms: int

    def __post_init__(self) -> None:
        if not self.filename or "/" in self.filename or "\\" in self.filename:
            raise ValidationError("prepared audio filename must be plain")
        if self.mime_type.count("/") != 1:
            raise ValidationError("prepared audio MIME type is invalid")
        if isinstance(self.offset_ms, bool) or self.offset_ms < 0:
            raise ValidationError("prepared audio offset must be non-negative")
        if isinstance(self.duration_ms, bool) or self.duration_ms <= 0:
            raise ValidationError("prepared audio duration must be positive")


class SubtitleSource(Protocol):
    @property
    def source_id(self) -> str: ...

    async def find(
        self,
        artifact: Artifact,
        *,
        preferred_languages: tuple[str, ...],
    ) -> TranscriptChunk | None: ...


class AudioPreparer(Protocol):
    def open(
        self,
        artifact: Artifact,
    ) -> AbstractAsyncContextManager[tuple[PreparedAudio, ...]]: ...


class TranscriptionProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    async def transcribe(
        self,
        audio: tuple[PreparedAudio, ...],
        request: TranscriptionRequest,
    ) -> tuple[TranscriptChunk, ...]: ...
