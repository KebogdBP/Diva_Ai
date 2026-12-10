from __future__ import annotations

import asyncio
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.ports.media import FFmpegJob
from diva.application.ports.processes import ProcessRequest
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.media.ffmpeg import FFmpegAdapter, FFprobeAdapter
from diva.infrastructure.processes import AsyncioProcessRunner

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg toolchain is not installed",
)


class LocalStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def local_path(self, item):
        yield self.path


def artifact(path: Path) -> Artifact:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("00000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000002")),
        UserId(1),
        ArtifactKind.VIDEO,
        ArtifactRole.INPUT,
        "workspaces/1/op/artifacts/item",
        path.name,
        "video/mp4",
        path.stat().st_size,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


def test_small_golden_video_can_be_probed_and_extracts_audio(tmp_path: Path) -> None:
    fixture = tmp_path / "golden.mp4"
    ffmpeg_path = shutil.which("ffmpeg")
    assert ffmpeg_path is not None
    subprocess.run(  # noqa: S603 - fixed integration-test tool with explicit argv
        [
            ffmpeg_path,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:r=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=8000",
            "-t",
            "1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-y",
            str(fixture),
        ],
        check=True,
        timeout=15,
    )
    runner = AsyncioProcessRunner()
    item = artifact(fixture)
    info = asyncio.run(FFprobeAdapter(LocalStore(fixture), runner).inspect(item))
    assert 900 <= info.duration_ms <= 1100
    assert (info.width, info.height, info.audio_codec) == (160, 120, "aac")

    source = FFmpegAdapter(LocalStore(fixture), runner).process(
        item,
        FFmpegJob(
            "result.mp3",
            "audio/mpeg",
            ("-vn", "-c:a", "libmp3lame", "-b:a", "64k"),
            timedelta(seconds=15),
        ),
    )

    async def consume() -> tuple[int, bytes]:
        async with source.open() as incoming:
            data = b"".join([part async for part in incoming.chunks])
            return incoming.declared_size_bytes or 0, data

    declared_size, data = asyncio.run(consume())
    assert declared_size == len(data)
    assert data.startswith(b"ID3")


def test_pinned_ytdlp_cli_is_available() -> None:
    result = asyncio.run(
        AsyncioProcessRunner().run(
            ProcessRequest(("diva-ytdlp", "--version"), timedelta(seconds=10))
        )
    )
    assert result.returncode == 0
    assert result.stdout.strip() == b"2026.12.06"
