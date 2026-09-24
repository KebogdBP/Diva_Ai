from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.application.ports.processes import ProcessResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.intelligence.audio import FFmpegAudioPreparer


def artifact(path: Path, kind: ArtifactKind = ArtifactKind.VIDEO) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("10000000-0000-4000-8000-000000000001")),
        OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        UserId(1),
        kind,
        ArtifactRole.INPUT,
        "workspaces/1/op/artifacts/input",
        path.name,
        "video/mp4",
        path.stat().st_size,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def local_path(self, item):
        yield self.path


class Probe:
    def __init__(self, duration_ms: int) -> None:
        self.duration_ms = duration_ms

    async def inspect(self, item):
        return SimpleNamespace(duration_ms=self.duration_ms)


class Runner:
    def __init__(self, *, returncode: int = 0, output: bytes | None = b"mp3") -> None:
        self.returncode = returncode
        self.output = output
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        if self.output is not None:
            Path(request.argv[-1]).write_bytes(self.output)
        return ProcessResult(request.argv, self.returncode, b"", b"")


def test_preparer_chunks_media_and_keeps_files_open(tmp_path: Path) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"video")
    runner = Runner()
    preparer = FFmpegAudioPreparer(
        Store(source),
        Probe(2_500),
        runner,
        chunk_duration_ms=1_000,
    )

    async def scenario() -> None:
        async with preparer.open(artifact(source)) as chunks:
            assert [(item.offset_ms, item.duration_ms) for item in chunks] == [
                (0, 1_000),
                (1_000, 1_000),
                (2_000, 500),
            ]
            assert [item.content.read() for item in chunks] == [b"mp3"] * 3
            assert all(Path(call.argv[-1]).name.startswith("chunk-") for call in runner.calls)

    asyncio.run(scenario())


@pytest.mark.parametrize("value", [0, -1])
def test_preparer_rejects_invalid_limits(tmp_path: Path, value: int) -> None:
    with pytest.raises(ValueError):
        FFmpegAudioPreparer(Store(tmp_path), Probe(1), Runner(), chunk_duration_ms=value)


@pytest.mark.parametrize(
    ("kind", "duration", "returncode", "output", "max_bytes", "error"),
    [
        (ArtifactKind.IMAGE, 1_000, 0, b"x", 10, UnsupportedInputError),
        (ArtifactKind.AUDIO, 0, 0, b"x", 10, UnsupportedInputError),
        (ArtifactKind.AUDIO, 2_000, 0, b"x", 10, LimitExceededError),
        (ArtifactKind.AUDIO, 1_000, 1, b"x", 10, UnsupportedInputError),
        (ArtifactKind.AUDIO, 1_000, 0, None, 10, UnsupportedInputError),
        (ArtifactKind.AUDIO, 1_000, 0, b"", 10, UnsupportedInputError),
        (ArtifactKind.AUDIO, 1_000, 0, b"too-big", 2, LimitExceededError),
    ],
)
def test_preparer_rejects_unsupported_or_over_limit_media(
    tmp_path: Path,
    kind: ArtifactKind,
    duration: int,
    returncode: int,
    output: bytes | None,
    max_bytes: int,
    error: type[Exception],
) -> None:
    source = tmp_path / "input.bin"
    source.write_bytes(b"source")
    preparer = FFmpegAudioPreparer(
        Store(source),
        Probe(duration),
        Runner(returncode=returncode, output=output),
        max_duration_ms=1_500,
        max_chunk_bytes=max_bytes,
    )

    async def scenario() -> None:
        async with preparer.open(artifact(source, kind)):
            pass

    with pytest.raises(error):
        asyncio.run(scenario())
