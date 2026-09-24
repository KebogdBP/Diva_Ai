"""Contracts for media inspection, processing and network download."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from diva.application.ports.files import ContentSource
from diva.core.artifacts import Artifact
from diva.core.errors import ValidationError
from diva.core.media import MediaInfo, MediaKind, MediaProgress

type ProgressCallback = Callable[[MediaProgress], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class FFmpegJob:
    output_filename: str
    output_mime_type: str
    output_arguments: tuple[str, ...]
    timeout: timedelta
    expected_duration_ms: int | None = None

    def __post_init__(self) -> None:
        if not self.output_filename or "/" in self.output_filename or "\\" in self.output_filename:
            raise ValidationError("media output filename must be a plain filename")
        if self.output_mime_type.count("/") != 1:
            raise ValidationError("media output MIME type is invalid")
        if not self.output_arguments or any(
            not argument or "\x00" in argument for argument in self.output_arguments
        ):
            raise ValidationError("FFmpeg output arguments must not be empty")
        if self.timeout <= timedelta(0):
            raise ValidationError("FFmpeg timeout must be positive")
        if self.expected_duration_ms is not None and self.expected_duration_ms <= 0:
            raise ValidationError("FFmpeg expected duration must be positive")


@dataclass(frozen=True, slots=True)
class DownloadJob:
    url: str
    kind: MediaKind
    output_filename: str
    max_items: int
    max_bytes: int
    timeout: timedelta

    def __post_init__(self) -> None:
        if not self.url.strip():
            raise ValidationError("download URL must not be empty")
        if not self.output_filename or "/" in self.output_filename or "\\" in self.output_filename:
            raise ValidationError("download output filename must be a plain filename")
        if self.max_items <= 0 or self.max_bytes <= 0:
            raise ValidationError("download limits must be positive")
        if self.timeout <= timedelta(0):
            raise ValidationError("download timeout must be positive")


class MediaProbe(Protocol):
    async def inspect(self, artifact: Artifact) -> MediaInfo: ...


class MediaProcessor(Protocol):
    def process(
        self,
        artifact: Artifact,
        job: FFmpegJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource: ...


class MediaDownloader(Protocol):
    def download(
        self,
        job: DownloadJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource: ...
