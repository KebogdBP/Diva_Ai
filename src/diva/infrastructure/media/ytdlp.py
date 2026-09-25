"""yt-dlp content source with bounded playlists and guarded initial DNS."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import tempfile
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from diva.application.ports.files import IncomingContent
from diva.application.ports.media import DownloadJob, ProgressCallback
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.errors import (
    LimitExceededError,
    TemporaryUnavailableError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.media import MediaKind, MediaProgress, ProgressUnit, TimeRange
from diva.infrastructure.intake.http import AddressResolver, SystemAddressResolver

_MIME_TYPES = {
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "video/webm",
}


class YtDlpAdapter:
    def __init__(
        self,
        runner: ProcessRunner,
        *,
        resolver: AddressResolver | None = None,
        executable: str = "yt-dlp",
        max_playlist_items: int = 10,
        chunk_size: int = 64 * 1024,
        proxy_url: str | None = None,
        concurrent_fragments: int = 4,
        ffmpeg_executable: str = "ffmpeg",
        ffprobe_executable: str = "ffprobe",
    ) -> None:
        if max_playlist_items <= 0 or chunk_size <= 0 or concurrent_fragments <= 0:
            raise ValidationError("yt-dlp limits must be positive")
        self._runner = runner
        self._resolver = resolver or SystemAddressResolver()
        self._executable = executable
        self._max_playlist_items = max_playlist_items
        self._chunk_size = chunk_size
        self._proxy_url = proxy_url
        self._concurrent_fragments = concurrent_fragments
        self._ffmpeg_executable = ffmpeg_executable
        self._ffprobe_executable = ffprobe_executable

    def download(
        self,
        job: DownloadJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> _YtDlpContentSource:
        if job.max_items > self._max_playlist_items:
            raise LimitExceededError("requested playlist exceeds configured limit")
        return _YtDlpContentSource(
            self._runner,
            self._resolver,
            self._executable,
            job,
            self._chunk_size,
            progress,
            self._proxy_url,
            self._concurrent_fragments,
            self._ffmpeg_executable,
            self._ffprobe_executable,
        )


class _YtDlpContentSource:
    def __init__(
        self,
        runner: ProcessRunner,
        resolver: AddressResolver,
        executable: str,
        job: DownloadJob,
        chunk_size: int,
        progress: ProgressCallback | None,
        proxy_url: str | None,
        concurrent_fragments: int,
        ffmpeg_executable: str,
        ffprobe_executable: str,
    ) -> None:
        self._runner = runner
        self._resolver = resolver
        self._executable = executable
        self._job = job
        self._chunk_size = chunk_size
        self._progress = progress
        self._proxy_url = proxy_url
        self._concurrent_fragments = concurrent_fragments
        self._ffmpeg_executable = ffmpeg_executable
        self._ffprobe_executable = ffprobe_executable

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        await validate_public_media_url(self._job.url, self._resolver)
        with tempfile.TemporaryDirectory(prefix="diva-download-") as directory:
            root = Path(directory)
            template = root / f"{Path(self._job.output_filename).stem}.%(ext)s"
            argv = [
                self._executable,
                "--no-config",
                "--no-update",
                "--no-warnings",
                "--no-progress",
                "--newline",
                "--progress-template",
                "download:%(progress.downloaded_bytes)s/%(progress.total_bytes_estimate)s",
                "--playlist-end",
                str(self._job.max_items),
                "--retries",
                "5",
                "--fragment-retries",
                "5",
                "--concurrent-fragments",
                str(self._concurrent_fragments),
                "--max-filesize",
                str(self._job.max_bytes),
                "--output",
                str(template),
            ]
            if self._job.max_items == 1:
                argv.append("--no-playlist")
            if self._proxy_url is not None:
                argv.extend(("--proxy", self._proxy_url))
            if self._job.kind is MediaKind.AUDIO:
                bitrate = self._job.audio_bitrate_kbps or 192
                argv.extend(
                    (
                        "--extract-audio",
                        "--audio-format",
                        "mp3",
                        "--audio-quality",
                        f"{bitrate}K",
                    )
                )
            else:
                argv.extend(
                    (
                        "--format",
                        _video_format(self._job.video_height),
                        "--merge-output-format",
                        "mp4",
                    )
                )
            argv.append(self._job.url)
            result = await self._runner.run(
                ProcessRequest(
                    tuple(argv),
                    self._job.timeout,
                    cwd=root,
                    stdout_line_handler=self._handle_progress,
                )
            )
            if result.returncode != 0:
                raise TemporaryUnavailableError("yt-dlp download failed")
            outputs = tuple(
                path
                for path in root.iterdir()
                if path.is_file() and not path.name.endswith((".part", ".ytdl"))
            )
            if len(outputs) != 1:
                raise LimitExceededError("download must produce exactly one media file")
            output = outputs[0]
            if self._job.time_range is not None:
                output = await self._trim_video(output, self._job.time_range, root)
            size = output.stat().st_size
            if size <= 0:
                raise TemporaryUnavailableError("yt-dlp produced an empty output")
            if size > self._job.max_bytes:
                raise LimitExceededError("download exceeded its byte limit")
            mime_type = _MIME_TYPES.get(output.suffix.lower(), "application/octet-stream")
            yield IncomingContent(
                output.name,
                mime_type,
                size,
                _file_chunks(output, self._chunk_size),
            )

    async def _trim_video(self, source: Path, time_range: TimeRange, root: Path) -> Path:
        duration_ms = await self._probe_duration_ms(source)
        if time_range.end_ms > duration_ms:
            raise ValidationError("requested media segment exceeds input duration")
        output = root / f"{source.stem}-trimmed.mp4"
        result = await self._runner.run(
            ProcessRequest(
                (
                    self._ffmpeg_executable,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-ss",
                    _timestamp(time_range.start_ms),
                    "-i",
                    str(source),
                    "-t",
                    _timestamp(time_range.duration_ms),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a?",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "23",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-movflags",
                    "+faststart",
                    str(output),
                ),
                self._job.timeout,
                cwd=root,
            )
        )
        if result.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
            raise UnsupportedInputError("FFmpeg could not trim downloaded video")
        source.unlink(missing_ok=True)
        return output

    async def _probe_duration_ms(self, source: Path) -> int:
        result = await self._runner.run(
            ProcessRequest(
                (
                    self._ffprobe_executable,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(source),
                ),
                self._job.timeout,
            )
        )
        if result.returncode != 0:
            raise UnsupportedInputError("FFprobe could not inspect downloaded video")
        try:
            payload = json.loads(result.stdout)
            duration_ms = round(float(payload["format"]["duration"]) * 1000)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise UnsupportedInputError("FFprobe returned invalid video duration") from error
        if duration_ms <= 0:
            raise UnsupportedInputError("downloaded video duration is unavailable")
        return duration_ms

    async def _handle_progress(self, line: bytes) -> None:
        if self._progress is None or not line.startswith(b"download:"):
            return
        downloaded, separator, total = line.removeprefix(b"download:").partition(b"/")
        if not separator:
            return
        try:
            completed_bytes = int(downloaded)
            total_bytes = int(total)
        except ValueError:
            return
        if total_bytes <= 0:
            return
        await self._progress(MediaProgress(completed_bytes, total_bytes, ProgressUnit.BYTES))


async def validate_public_media_url(url: str, resolver: AddressResolver) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ValidationError("only absolute HTTP(S) download URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("download URL credentials are not allowed")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValidationError("download URL port is invalid") from error
    addresses = await resolver.resolve(parsed.hostname, port)
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValidationError("download URL resolves to a non-public address")


def _video_format(height: int | None) -> str:
    if height is None:
        return (
            "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo+bestaudio/best[ext=mp4]/best"
        )
    return (
        f"bestvideo[ext=mp4][vcodec^=avc1][height<={height}]+bestaudio[ext=m4a]/"
        f"bestvideo[ext=mp4][height<={height}]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={height}]+bestaudio/"
        f"best[ext=mp4][height<={height}]/best[height<={height}]/"
        "best[ext=mp4]/best"
    )


def _timestamp(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"


async def _file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)
