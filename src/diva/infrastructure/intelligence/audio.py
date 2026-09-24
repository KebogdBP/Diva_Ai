"""Bounded FFmpeg audio preparation for transcription providers."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path

from diva.application.ports.files import ArtifactStore
from diva.application.ports.media import MediaProbe
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import LimitExceededError, TemporaryUnavailableError, UnsupportedInputError
from diva.intelligence.contracts import PreparedAudio


class FFmpegAudioPreparer:
    """Convert audio/video to small, deterministic MP3 chunks in a temporary directory."""

    def __init__(
        self,
        store: ArtifactStore,
        probe: MediaProbe,
        runner: ProcessRunner,
        *,
        executable: str = "ffmpeg",
        chunk_duration_ms: int = 20 * 60 * 1_000,
        max_duration_ms: int = 4 * 60 * 60 * 1_000,
        max_chunk_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        if chunk_duration_ms <= 0 or max_duration_ms <= 0 or max_chunk_bytes <= 0:
            raise ValueError("audio preparation limits must be positive")
        self._store = store
        self._probe = probe
        self._runner = runner
        self._executable = executable
        self._chunk_duration_ms = chunk_duration_ms
        self._max_duration_ms = max_duration_ms
        self._max_chunk_bytes = max_chunk_bytes

    def open(
        self,
        artifact: Artifact,
    ) -> AbstractAsyncContextManager[tuple[PreparedAudio, ...]]:
        return self._open(artifact)

    @asynccontextmanager
    async def _open(self, artifact: Artifact) -> AsyncIterator[tuple[PreparedAudio, ...]]:
        if artifact.kind not in {ArtifactKind.AUDIO, ArtifactKind.VIDEO}:
            raise UnsupportedInputError("audio preparation requires audio or video")
        info = await self._probe.inspect(artifact)
        if info.duration_ms <= 0:
            raise UnsupportedInputError("media duration is unavailable")
        if info.duration_ms > self._max_duration_ms:
            raise LimitExceededError("media is too long for transcription")

        with tempfile.TemporaryDirectory(prefix="diva-transcription-") as directory:
            root = Path(directory)
            paths: list[tuple[Path, int, int]] = []
            async with self._store.local_path(artifact) as source_path:
                for index, offset_ms in enumerate(
                    range(0, info.duration_ms, self._chunk_duration_ms)
                ):
                    duration_ms = min(
                        self._chunk_duration_ms,
                        info.duration_ms - offset_ms,
                    )
                    output_path = root / f"chunk-{index:04d}.mp3"
                    result = await self._runner.run(
                        ProcessRequest(
                            (
                                self._executable,
                                "-nostdin",
                                "-hide_banner",
                                "-y",
                                "-ss",
                                _seconds(offset_ms),
                                "-t",
                                _seconds(duration_ms),
                                "-i",
                                str(source_path),
                                "-vn",
                                "-ac",
                                "1",
                                "-ar",
                                "16000",
                                "-c:a",
                                "libmp3lame",
                                "-b:a",
                                "64k",
                                str(output_path),
                            ),
                            timeout=timedelta(minutes=20),
                        )
                    )
                    if result.returncode != 0 or not output_path.is_file():
                        raise UnsupportedInputError("FFmpeg could not prepare transcription audio")
                    size = output_path.stat().st_size
                    if size <= 0:
                        raise UnsupportedInputError("FFmpeg produced empty transcription audio")
                    if size > self._max_chunk_bytes:
                        raise LimitExceededError("prepared audio chunk exceeds provider limit")
                    paths.append((output_path, offset_ms, duration_ms))

            async with AsyncExitStack() as stack:
                prepared: list[PreparedAudio] = []
                try:
                    for path, offset_ms, duration_ms in paths:
                        handle = await asyncio.to_thread(path.open, "rb")
                        stack.callback(handle.close)
                        prepared.append(
                            PreparedAudio(
                                path.name,
                                "audio/mpeg",
                                handle,
                                offset_ms,
                                duration_ms,
                            )
                        )
                except OSError as error:
                    raise TemporaryUnavailableError("prepared audio could not be opened") from error
                yield tuple(prepared)


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1_000:.3f}"
