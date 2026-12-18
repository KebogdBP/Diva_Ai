"""FFprobe and FFmpeg adapters over the managed process boundary."""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import overload

from diva.application.ports.files import ArtifactStore, IncomingContent
from diva.application.ports.media import FFmpegJob, ProgressCallback
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.artifacts import Artifact
from diva.core.errors import UnsupportedInputError
from diva.core.media import MediaInfo, MediaProgress


class FFprobeAdapter:
    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        *,
        executable: str = "ffprobe",
    ) -> None:
        self._store = store
        self._runner = runner
        self._executable = executable

    async def inspect(self, artifact: Artifact) -> MediaInfo:
        async with self._store.local_path(artifact) as source_path:
            result = await self._runner.run(
                ProcessRequest(
                    (
                        self._executable,
                        "-v",
                        "error",
                        "-show_format",
                        "-show_streams",
                        "-of",
                        "json",
                        str(source_path),
                    ),
                    timeout=timedelta(seconds=30),
                )
            )
        if result.returncode != 0:
            raise UnsupportedInputError("FFprobe could not inspect media")
        try:
            payload = json.loads(result.stdout)
            return _parse_probe(payload)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise UnsupportedInputError("FFprobe returned invalid metadata") from error


class FFmpegAdapter:
    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        *,
        executable: str = "ffmpeg",
        chunk_size: int = 64 * 1024,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("media chunk size must be positive")
        self._store = store
        self._runner = runner
        self._executable = executable
        self._chunk_size = chunk_size

    def process(
        self,
        artifact: Artifact,
        job: FFmpegJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> _FFmpegContentSource:
        return _FFmpegContentSource(
            self._store,
            self._runner,
            self._executable,
            artifact,
            job,
            self._chunk_size,
            progress,
        )

    def attach_cover(
        self,
        media: Artifact,
        cover: Artifact,
        job: FFmpegJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> _FFmpegCoverContentSource:
        return _FFmpegCoverContentSource(
            self._store,
            self._runner,
            self._executable,
            media,
            cover,
            job,
            self._chunk_size,
            progress,
        )


class _FFmpegContentSource:
    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        executable: str,
        artifact: Artifact,
        job: FFmpegJob,
        chunk_size: int,
        progress: ProgressCallback | None,
    ) -> None:
        self._store = store
        self._runner = runner
        self._executable = executable
        self._artifact = artifact
        self._job = job
        self._chunk_size = chunk_size
        self._progress = progress

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        with tempfile.TemporaryDirectory(prefix="diva-media-") as directory:
            output_path = Path(directory) / self._job.output_filename
            async with self._store.local_path(self._artifact) as source_path:
                argv = (
                    self._executable,
                    "-nostdin",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(source_path),
                    *self._job.output_arguments,
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    str(output_path),
                )
                progress_parser = _FFmpegProgressParser(
                    self._job.expected_duration_ms,
                    self._progress,
                )
                result = await self._runner.run(
                    ProcessRequest(
                        argv,
                        self._job.timeout,
                        stdout_line_handler=progress_parser.handle,
                    )
                )
            if result.returncode != 0 or not output_path.is_file():
                raise UnsupportedInputError("FFmpeg could not process media")
            size = output_path.stat().st_size
            if size <= 0:
                raise UnsupportedInputError("FFmpeg produced an empty output")
            yield IncomingContent(
                self._job.output_filename,
                self._job.output_mime_type,
                size,
                _file_chunks(output_path, self._chunk_size),
            )


class _FFmpegCoverContentSource:
    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        executable: str,
        media: Artifact,
        cover: Artifact,
        job: FFmpegJob,
        chunk_size: int,
        progress: ProgressCallback | None,
    ) -> None:
        self._store = store
        self._runner = runner
        self._executable = executable
        self._media = media
        self._cover = cover
        self._job = job
        self._chunk_size = chunk_size
        self._progress = progress

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        with tempfile.TemporaryDirectory(prefix="diva-media-cover-") as directory:
            output_path = Path(directory) / self._job.output_filename
            async with (
                self._store.local_path(self._media) as media_path,
                self._store.local_path(self._cover) as cover_path,
            ):
                argv = (
                    self._executable,
                    "-nostdin",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(media_path),
                    "-i",
                    str(cover_path),
                    *self._job.output_arguments,
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    str(output_path),
                )
                progress_parser = _FFmpegProgressParser(
                    self._job.expected_duration_ms,
                    self._progress,
                )
                result = await self._runner.run(
                    ProcessRequest(
                        argv,
                        self._job.timeout,
                        stdout_line_handler=progress_parser.handle,
                    )
                )
            if result.returncode != 0 or not output_path.is_file():
                raise UnsupportedInputError("FFmpeg could not attach media cover")
            size = output_path.stat().st_size
            if size <= 0:
                raise UnsupportedInputError("FFmpeg produced an empty covered media file")
            yield IncomingContent(
                self._job.output_filename,
                self._job.output_mime_type,
                size,
                _file_chunks(output_path, self._chunk_size),
            )


async def _file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)


class _FFmpegProgressParser:
    def __init__(
        self,
        total_ms: int | None,
        callback: ProgressCallback | None,
    ) -> None:
        self._total_ms = total_ms
        self._callback = callback

    async def handle(self, line: bytes) -> None:
        if self._total_ms is None or self._callback is None:
            return
        key, separator, raw_value = line.partition(b"=")
        if not separator:
            return
        if key == b"progress" and raw_value == b"end":
            await self._callback(MediaProgress(self._total_ms, self._total_ms))
            return
        if key not in {b"out_time_us", b"out_time_ms"}:
            return
        try:
            completed_ms = int(raw_value) // 1000
        except ValueError:
            return
        await self._callback(MediaProgress(completed_ms, self._total_ms))


def _parse_probe(payload: object) -> MediaInfo:
    if not isinstance(payload, dict):
        raise TypeError("probe payload must be an object")
    format_data = _mapping(payload["format"])
    streams_raw = payload["streams"]
    if not isinstance(streams_raw, list):
        raise TypeError("probe streams must be a list")
    streams = tuple(_mapping(stream) for stream in streams_raw)
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    duration_seconds = _number(format_data.get("duration", 0), float)
    size = _number(format_data.get("size", 0), int)
    return MediaInfo(
        duration_ms=round(duration_seconds * 1000),
        format_name=str(format_data["format_name"]),
        size_bytes=size,
        video_codec=_optional_string(video, "codec_name"),
        audio_codec=_optional_string(audio, "codec_name"),
        width=_optional_int(video, "width"),
        height=_optional_int(video, "height"),
        sample_rate_hz=_optional_int(audio, "sample_rate"),
        channels=_optional_int(audio, "channels"),
    )


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise TypeError("probe entry must be an object")
    return value


def _optional_string(value: Mapping[str, object] | None, key: str) -> str | None:
    if value is None or key not in value:
        return None
    return str(value[key])


def _optional_int(value: Mapping[str, object] | None, key: str) -> int | None:
    if value is None or key not in value:
        return None
    return _number(value[key], int)


@overload
def _number(value: object, converter: type[int]) -> int: ...


@overload
def _number(value: object, converter: type[float]) -> float: ...


def _number(value: object, converter: type[int] | type[float]) -> int | float:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise TypeError("probe numeric value is invalid")
    return converter(value)
