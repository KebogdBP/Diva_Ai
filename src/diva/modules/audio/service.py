"""Typed Audio use cases with no dependency on the Video module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from diva.application.ports.files import ContentSource
from diva.application.ports.media import (
    DownloadJob,
    FFmpegJob,
    MediaCoverProcessor,
    MediaDownloader,
    MediaProbe,
    MediaProcessor,
    ProgressCallback,
)
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.media import MediaFormat, MediaInfo, MediaKind, TimeRange

_AUDIO_FORMATS = frozenset(
    {
        MediaFormat.MP3,
        MediaFormat.M4A,
        MediaFormat.OGG,
        MediaFormat.OPUS,
        MediaFormat.WAV,
        MediaFormat.FLAC,
    }
)
_MIME_TYPES = {
    MediaFormat.MP3: "audio/mpeg",
    MediaFormat.M4A: "audio/mp4",
    MediaFormat.OGG: "audio/ogg",
    MediaFormat.OPUS: "audio/ogg",
    MediaFormat.WAV: "audio/wav",
    MediaFormat.FLAC: "audio/flac",
}
_CODECS = {
    MediaFormat.MP3: "libmp3lame",
    MediaFormat.M4A: "aac",
    MediaFormat.OGG: "libopus",
    MediaFormat.OPUS: "libopus",
    MediaFormat.WAV: "pcm_s16le",
    MediaFormat.FLAC: "flac",
}


@dataclass(frozen=True, slots=True)
class AudioConvertCommand:
    artifact: Artifact
    target_format: MediaFormat
    bitrate_kbps: int = 192


@dataclass(frozen=True, slots=True)
class AudioTrimCommand:
    artifact: Artifact
    time_range: TimeRange


@dataclass(frozen=True, slots=True)
class AudioCoverCommand:
    artifact: Artifact
    cover: Artifact


@dataclass(frozen=True, slots=True)
class AudioExtractCommand:
    artifact: Artifact
    bitrate_kbps: int = 192


@dataclass(frozen=True, slots=True)
class AudioDownloadCommand:
    url: str
    max_bytes: int
    max_items: int = 1
    bitrate_kbps: int = 192
    time_range: TimeRange | None = None


class AudioService:
    def __init__(
        self,
        probe: MediaProbe,
        processor: MediaProcessor,
        downloader: MediaDownloader,
        cover_processor: MediaCoverProcessor | None = None,
    ) -> None:
        self._probe = probe
        self._processor = processor
        self._downloader = downloader
        self._cover_processor = cover_processor

    async def inspect(self, artifact: Artifact) -> MediaInfo:
        _require_audio(artifact)
        return await self._probe.inspect(artifact)

    def download(
        self,
        command: AudioDownloadCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        if not 1 <= command.max_items <= 10:
            raise LimitExceededError("audio playlist size must be between 1 and 10")
        if command.bitrate_kbps not in {128, 192, 320}:
            raise ValidationError("audio bitrate must be 128, 192 or 320")
        if command.time_range is not None and command.time_range.duration_ms > 2 * 60 * 60 * 1000:
            raise LimitExceededError("requested media segment is too long")
        return self._downloader.download(
            DownloadJob(
                command.url,
                MediaKind.AUDIO,
                "audio.mp3",
                command.max_items,
                command.max_bytes,
                timedelta(minutes=20),
                audio_bitrate_kbps=command.bitrate_kbps,
                time_range=command.time_range,
            ),
            progress=progress,
        )

    async def extract_from_video(
        self,
        command: AudioExtractCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        if command.artifact.kind is not ArtifactKind.VIDEO:
            raise UnsupportedInputError("audio extraction requires a video artifact")
        _validate_bitrate(command.bitrate_kbps)
        info = await self._probe.inspect(command.artifact)
        return self._processor.process(
            command.artifact,
            _audio_job(
                "audio.mp3",
                MediaFormat.MP3,
                command.bitrate_kbps,
                timedelta(minutes=20),
                info.duration_ms or None,
            ),
            progress=progress,
        )

    async def convert(
        self,
        command: AudioConvertCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        _require_audio(command.artifact)
        if command.target_format not in _AUDIO_FORMATS:
            raise UnsupportedInputError("unsupported target audio format")
        _validate_bitrate(command.bitrate_kbps)
        info = await self._probe.inspect(command.artifact)
        return self._processor.process(
            command.artifact,
            _audio_job(
                _output_filename(command.artifact, command.target_format.value),
                command.target_format,
                command.bitrate_kbps,
                timedelta(minutes=15),
                info.duration_ms or None,
            ),
            progress=progress,
        )

    async def compress(
        self,
        command: AudioConvertCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        if command.target_format not in {MediaFormat.MP3, MediaFormat.M4A, MediaFormat.OGG}:
            raise UnsupportedInputError("audio compression requires a lossy target format")
        return await self.convert(command, progress=progress)

    async def trim(
        self,
        command: AudioTrimCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        info = await self.inspect(command.artifact)
        if command.time_range.duration_ms > 4 * 60 * 60 * 1000:
            raise LimitExceededError("requested audio segment is too long")
        if info.duration_ms <= 0 or command.time_range.end_ms > info.duration_ms:
            raise ValidationError("requested audio segment exceeds input duration")
        return self._processor.process(
            command.artifact,
            FFmpegJob(
                "audio-trim.mp3",
                "audio/mpeg",
                (
                    "-ss",
                    _timestamp(command.time_range.start_ms),
                    "-t",
                    _timestamp(command.time_range.duration_ms),
                    "-vn",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "192k",
                ),
                timedelta(minutes=15),
                command.time_range.duration_ms,
            ),
            progress=progress,
        )

    async def add_cover(
        self,
        command: AudioCoverCommand,
        *,
        progress: ProgressCallback | None = None,
    ) -> ContentSource:
        _require_audio(command.artifact)
        if command.cover.kind is not ArtifactKind.IMAGE:
            raise UnsupportedInputError("audio cover must be an image")
        if self._cover_processor is None:
            raise UnsupportedInputError("audio cover processing is unavailable")
        info = await self._probe.inspect(command.artifact)
        return self._cover_processor.attach_cover(
            command.artifact,
            command.cover,
            FFmpegJob(
                _output_filename(command.artifact, "mp3", suffix="-cover"),
                "audio/mpeg",
                (
                    "-map",
                    "0:a:0",
                    "-map",
                    "1:v:0",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "192k",
                    "-c:v",
                    "mjpeg",
                    "-disposition:v:0",
                    "attached_pic",
                    "-metadata:s:v:0",
                    "title=Cover",
                    "-metadata:s:v:0",
                    "comment=Cover",
                ),
                timedelta(minutes=15),
                info.duration_ms or None,
            ),
            progress=progress,
        )


def _audio_job(
    filename: str,
    target_format: MediaFormat,
    bitrate_kbps: int,
    timeout: timedelta,
    expected_duration_ms: int | None,
) -> FFmpegJob:
    arguments = ["-vn", "-c:a", _CODECS[target_format]]
    if target_format not in {MediaFormat.WAV, MediaFormat.FLAC}:
        arguments.extend(("-b:a", f"{bitrate_kbps}k"))
    return FFmpegJob(
        filename,
        _MIME_TYPES[target_format],
        tuple(arguments),
        timeout,
        expected_duration_ms,
    )


def _require_audio(artifact: Artifact) -> None:
    if artifact.kind is not ArtifactKind.AUDIO:
        raise UnsupportedInputError("audio capability requires an audio artifact")


def _validate_bitrate(bitrate_kbps: int) -> None:
    if isinstance(bitrate_kbps, bool) or not 32 <= bitrate_kbps <= 320:
        raise LimitExceededError("audio bitrate must be between 32 and 320 kbps")


def _timestamp(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"


def _output_filename(artifact: Artifact, extension: str, *, suffix: str = "") -> str:
    stem = (Path(artifact.filename).stem.strip() or "audio")[:180].rstrip()
    return f"{stem}{suffix}.{extension}"
