from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.ports.processes import ProcessResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.intelligence.subtitles import (
    FFmpegSubtitleSource,
    _parse_srt,
    _select_stream,
    _timecode,
)


def artifact(path: Path) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("10000000-0000-4000-8000-000000000001")),
        OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        UserId(1),
        ArtifactKind.VIDEO,
        ArtifactRole.INPUT,
        "workspaces/1/op/artifacts/input",
        path.name,
        "video/mp4",
        1,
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


class Runner:
    def __init__(self, *results: ProcessResult) -> None:
        self.results = list(results)
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        result = self.results.pop(0)
        return ProcessResult(request.argv, result.returncode, result.stdout, result.stderr)


def result(stdout: bytes, returncode: int = 0) -> ProcessResult:
    return ProcessResult(("tool",), returncode, stdout, b"")


def probe(*streams: object) -> bytes:
    return json.dumps({"streams": streams}).encode()


def test_embedded_subtitle_source_prefers_language_and_normalizes_srt(tmp_path: Path) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"x")
    srt = (
        b"1\n00:00:00,100 --> 00:00:01,500\n<i>Hello &amp; welcome</i>\n\n"
        b"2\n00:00:01,500 --> 00:00:02,000\nWorld\n"
    )
    runner = Runner(
        result(probe({"index": 2, "tags": {"language": "en"}}, {"index": 4})),
        result(srt),
    )
    adapter = FFmpegSubtitleSource(Store(source), runner)
    chunk = asyncio.run(adapter.find(artifact(source), preferred_languages=("en",)))
    assert chunk is not None
    assert chunk.language == "en" and chunk.duration_ms == 2_000
    assert [segment.text for segment in chunk.segments] == ["Hello & welcome", "World"]
    assert "0:2" in runner.calls[1].argv


def test_subtitle_source_falls_back_when_absent_or_unreadable(tmp_path: Path) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"x")
    absent = FFmpegSubtitleSource(Store(source), Runner(result(probe())))
    assert asyncio.run(absent.find(artifact(source), preferred_languages=())) is None

    unreadable = FFmpegSubtitleSource(
        Store(source),
        Runner(result(probe({"index": 1})), result(b"", returncode=1)),
    )
    assert asyncio.run(unreadable.find(artifact(source), preferred_languages=())) is None


@pytest.mark.parametrize("payload", [b"bad", b"{}", b'{"streams": {}}', b'{"streams":[1]}'])
def test_subtitle_source_rejects_invalid_probe_metadata(tmp_path: Path, payload: bytes) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"x")
    adapter = FFmpegSubtitleSource(Store(source), Runner(result(payload)))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(adapter.find(artifact(source), preferred_languages=()))


def test_subtitle_probe_failure_and_constructor_limit(tmp_path: Path) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"x")
    adapter = FFmpegSubtitleSource(Store(source), Runner(result(b"", returncode=1)))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(adapter.find(artifact(source), preferred_languages=()))
    with pytest.raises(ValueError):
        FFmpegSubtitleSource(Store(source), Runner(), max_output_bytes=0)


def test_srt_parser_skips_invalid_blocks_and_supports_long_timecodes() -> None:
    parsed = _parse_srt(
        b"bad\n\n1\n25:01:02.003 --> 25:01:02.003\nempty range\n\n"
        b"2\n25:01:02.003 --> 25:01:03.004\ntext\n"
    )
    assert len(parsed) == 1
    assert parsed[0].start_ms == _timecode("25:01:02.003")
    assert _select_stream(probe({"index": 3}), ()) == (3, "und")
