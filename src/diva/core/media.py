"""Media value objects shared by independent Video and Audio modules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from diva.core.errors import ValidationError


class MediaKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


class MediaFormat(StrEnum):
    MP4 = "mp4"
    WEBM = "webm"
    MKV = "mkv"
    MOV = "mov"
    MP3 = "mp3"
    M4A = "m4a"
    OGG = "ogg"
    OPUS = "opus"
    WAV = "wav"
    FLAC = "flac"
    GIF = "gif"


class ProgressUnit(StrEnum):
    TIME_MS = "time_ms"
    BYTES = "bytes"


@dataclass(frozen=True, slots=True)
class TimeRange:
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if isinstance(self.start_ms, bool) or self.start_ms < 0:
            raise ValidationError("media start must be a non-negative integer")
        if isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms:
            raise ValidationError("media end must be greater than start")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True, slots=True)
class MediaInfo:
    duration_ms: int
    format_name: str
    size_bytes: int
    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.duration_ms, bool)
            or isinstance(self.size_bytes, bool)
            or self.duration_ms < 0
            or self.size_bytes < 0
        ):
            raise ValidationError("media duration and size must not be negative")
        if not self.format_name.strip():
            raise ValidationError("media format name must not be empty")
        for name, value in (
            ("width", self.width),
            ("height", self.height),
            ("sample rate", self.sample_rate_hz),
            ("channels", self.channels),
        ):
            if value is not None and (isinstance(value, bool) or value <= 0):
                raise ValidationError(f"media {name} must be positive")


@dataclass(frozen=True, slots=True)
class MediaProgress:
    completed: int
    total: int
    unit: ProgressUnit = ProgressUnit.TIME_MS

    def __post_init__(self) -> None:
        if (
            isinstance(self.completed, bool)
            or isinstance(self.total, bool)
            or self.completed < 0
            or self.total <= 0
        ):
            raise ValidationError("media progress values are outside their allowed range")

    @property
    def fraction(self) -> float:
        return min(self.completed / self.total, 1.0)
