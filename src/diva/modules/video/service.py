"""Typed Video use cases with no dependency on the Audio module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from diva.application.ports.files import ContentSource
from diva.application.ports.media import (
    DownloadJob,
    FFmpegJob,
    MediaDownloader,
    MediaProbe,
    MediaProcessor,
    ProgressCallback,
)
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.media import MediaFormat, MediaInfo, MediaKind, TimeRange

_VIDEO_FORMATS = frozenset({MediaFormat.MP4, MediaFormat.WEBM, MediaFormat.MKV})
_MIME_TYPES = {
    MediaFormat.MP4: "video/mp4",
    MediaFormat.WEBM: "video/webm",
    MediaFormat.MKV: "video/x-matroska",
}


@dataclass(frozen=True, slots=True)
class VideoConvertCommand:
    artifact: Artifact
    target_format: MediaFormat
    height: int | None = None
    crf: int = 23


@dataclass(frozen=True, slots=True)
class VideoTrimCommand:
    artifact: Artifact
    time_range: TimeRange


@dataclass(frozen=True, slots=True)
class VideoGifCommand:
    artifact: Artifact
    time_range: TimeRange
    width: int = 480
    fps: int = 12


@dataclass(frozen=True, slots=True)
class VideoDownloadCommand:
    url: str
    max_bytes: int
    max_items: int = 1
    height: int = 720
    time_range: TimeRange | None = None


class VideoService:
    def __init__(
        self,
        probe: MediaProbe,
        processor: MediaProcessor,
        downloader: MediaDownloader,
    ) -> None:
        self._probe = probe
        self._processor = processor
        self._downloader = downloader

    async def inspect(self, artifact: Artifact) -> MediaInfo:
        _require_video(artifact)
        return await self._probe.inspect(artifact)

    def download(
        self,
        command: VideoDownloadCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        if not 1 <= command.max_items <= 10:
            raise LimitExceededError("video playlist size must be between 1 and 10")
        if command.height not in {480, 720, 1080}:
            raise ValidationError("video height must be 480, 720 or 1080")
        if command.time_range is not None and command.time_range.duration_ms > 2 * 60 * 60 * 1000:
            raise LimitExceededError("requested media segment is too long")
        return self._downloader.download(
            DownloadJob(
                command.url,
                MediaKind.VIDEO,
                "video.mp4",
                command.max_items,
                command.max_bytes,
                timedelta(minutes=20),
                video_height=command.height,
                time_range=command.time_range,
            ),
            progress=progress,
        )

    async def convert(
        self,
        command: VideoConvertCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        _require_video(command.artifact)
        if command.target_format not in _VIDEO_FORMATS:
            raise UnsupportedInputError("unsupported target video format")
        if command.height is not None and not 144 <= command.height <= 2160:
            raise LimitExceededError("video height must be between 144 and 2160")
        if not 0 <= command.crf <= 51:
            raise LimitExceededError("video CRF must be between 0 and 51")
        info = await self._probe.inspect(command.artifact)
        arguments = ["-map", "0:v:0", "-map", "0:a?", "-c:v"]
        if command.target_format is MediaFormat.WEBM:
            arguments.extend(("libvpx-vp9", "-c:a", "libopus"))
        else:
            arguments.extend(("libx264", "-c:a", "aac"))
        arguments.extend(("-crf", str(command.crf)))
        if command.height is not None:
            arguments.extend(("-vf", f"scale=-2:{command.height}"))
        return self._processor.process(
            command.artifact,
            FFmpegJob(
                f"video.{command.target_format}",
                _MIME_TYPES[command.target_format],
                tuple(arguments),
                timedelta(minutes=20),
                info.duration_ms or None,
            ),
            progress=progress,
        )

    async def trim(
        self,
        command: VideoTrimCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        info = await self.inspect(command.artifact)
        _validate_range(command.time_range, info, max_duration_ms=2 * 60 * 60 * 1000)
        return self._processor.process(
            command.artifact,
            FFmpegJob(
                "video-trim.mp4",
                "video/mp4",
                (
                    "-ss",
                    _timestamp(command.time_range.start_ms),
                    "-t",
                    _timestamp(command.time_range.duration_ms),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a?",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                ),
                timedelta(minutes=20),
                command.time_range.duration_ms,
            ),
            progress=progress,
        )

    async def gif(
        self,
        command: VideoGifCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        info = await self.inspect(command.artifact)
        _validate_range(command.time_range, info, max_duration_ms=15_000)
        if not 64 <= command.width <= 1280:
            raise LimitExceededError("GIF width must be between 64 and 1280")
        if not 1 <= command.fps <= 30:
            raise LimitExceededError("GIF FPS must be between 1 and 30")
        filters = (
            f"fps={command.fps},scale={command.width}:-1:flags=lanczos,"
            "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        )
        return self._processor.process(
            command.artifact,
            FFmpegJob(
                "video.gif",
                "image/gif",
                (
                    "-ss",
                    _timestamp(command.time_range.start_ms),
                    "-t",
                    _timestamp(command.time_range.duration_ms),
                    "-vf",
                    filters,
                    "-loop",
                    "0",
                ),
                timedelta(minutes=10),
                command.time_range.duration_ms,
            ),
            progress=progress,
        )


def _require_video(artifact: Artifact) -> None:
    if artifact.kind is not ArtifactKind.VIDEO:
        raise UnsupportedInputError("video capability requires a video artifact")


def _validate_range(time_range: TimeRange, info: MediaInfo, *, max_duration_ms: int) -> None:
    if time_range.duration_ms > max_duration_ms:
        raise LimitExceededError("requested media segment is too long")
    if info.duration_ms <= 0 or time_range.end_ms > info.duration_ms:
        raise ValidationError("requested media segment exceeds input duration")


def _timestamp(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"
