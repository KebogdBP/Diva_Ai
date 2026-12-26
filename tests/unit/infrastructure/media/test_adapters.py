from __future__ import annotations

import asyncio
import io
import json
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.ports.media import DownloadJob, FFmpegJob
from diva.application.ports.processes import ProcessResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import (
    LimitExceededError,
    MediaRegionRestrictedError,
    MediaUnavailableError,
    MediaVerificationRequiredError,
    TemporaryUnavailableError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import MediaKind, TimeRange
from diva.infrastructure.media.ffmpeg import FFmpegAdapter, FFprobeAdapter
from diva.infrastructure.media.ytdlp import EmbeddedAudio, YtDlpAdapter, _EmbeddedAudioParser


def artifact(path: Path, kind: ArtifactKind = ArtifactKind.VIDEO) -> Artifact:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("00000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000002")),
        UserId(1),
        kind,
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


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def local_path(self, item):
        yield self.path


class Runner:
    def __init__(
        self,
        stdout: bytes = b"",
        returncode: int = 0,
        output: bytes | None = None,
        lines: tuple[bytes, ...] = (),
    ) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.output = output
        self.lines = lines
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        if self.output is not None:
            Path(request.argv[-1]).write_bytes(self.output)
        if request.stdout_line_handler is not None:
            for line in self.lines:
                await request.stdout_line_handler(line)
        return ProcessResult(request.argv, self.returncode, self.stdout, b"failure")


class Resolver:
    def __init__(self, addresses=("93.184.216.34",)) -> None:
        self.addresses = addresses

    async def resolve(self, hostname, port):
        return self.addresses


def probe_payload() -> bytes:
    return json.dumps(
        {
            "format": {"duration": "1.25", "size": "42", "format_name": "mov,mp4"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 320, "height": 240},
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2},
            ],
        }
    ).encode()


def test_ffprobe_maps_json_to_typed_metadata(tmp_path: Path) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    runner = Runner(probe_payload())
    info = asyncio.run(FFprobeAdapter(Store(source), runner).inspect(artifact(source)))
    assert (info.duration_ms, info.size_bytes, info.width, info.sample_rate_hz) == (
        1250,
        42,
        320,
        48000,
    )
    assert runner.calls[0].argv[0] == "ffprobe"


@pytest.mark.parametrize(("stdout", "returncode"), [(b"not-json", 0), (probe_payload(), 1)])
def test_ffprobe_rejects_bad_tool_results(tmp_path: Path, stdout: bytes, returncode: int) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    with pytest.raises(UnsupportedInputError):
        asyncio.run(
            FFprobeAdapter(Store(source), Runner(stdout, returncode)).inspect(artifact(source))
        )


def test_ffmpeg_source_builds_no_shell_command_and_streams_output(tmp_path: Path) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    runner = Runner(output=b"result")
    content = FFmpegAdapter(Store(source), runner).process(
        artifact(source),
        FFmpegJob("out.mp4", "video/mp4", ("-metadata", "title=a;echo bad"), timedelta(seconds=3)),
    )

    async def consume() -> bytes:
        async with content.open() as incoming:
            assert incoming.declared_size_bytes == 6
            return b"".join([chunk async for chunk in incoming.chunks])

    assert asyncio.run(consume()) == b"result"
    assert runner.calls[0].argv[0] == "ffmpeg"
    assert "title=a;echo bad" in runner.calls[0].argv


def test_ffmpeg_cover_source_uses_two_managed_inputs(tmp_path: Path) -> None:
    source = tmp_path / "in.mp3"
    source.write_bytes(b"source")
    runner = Runner(output=b"covered")
    adapter = FFmpegAdapter(Store(source), runner)
    content = adapter.attach_cover(
        artifact(source, ArtifactKind.AUDIO),
        artifact(source, ArtifactKind.IMAGE),
        FFmpegJob(
            "covered.mp3",
            "audio/mpeg",
            ("-map", "0:a:0", "-map", "1:v:0", "-c:v", "mjpeg"),
            timedelta(seconds=3),
        ),
    )

    async def consume() -> bytes:
        async with content.open() as incoming:
            return b"".join([chunk async for chunk in incoming.chunks])

    assert asyncio.run(consume()) == b"covered"
    assert runner.calls[0].argv.count("-i") == 2
    assert "1:v:0" in runner.calls[0].argv


def test_ffmpeg_normalizes_machine_progress(tmp_path: Path) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    runner = Runner(
        output=b"result",
        lines=(b"unrelated", b"out_time_us=500000", b"out_time_us=bad", b"progress=end"),
    )
    reports = []

    async def progress(value) -> None:
        reports.append(value)

    content = FFmpegAdapter(Store(source), runner).process(
        artifact(source),
        FFmpegJob(
            "out.mp4",
            "video/mp4",
            ("-c", "copy"),
            timedelta(seconds=3),
            expected_duration_ms=1000,
        ),
        progress=progress,
    )

    async def consume() -> None:
        async with content.open() as incoming:
            _ = b"".join([chunk async for chunk in incoming.chunks])

    asyncio.run(consume())
    assert [report.fraction for report in reports] == [0.5, 1.0]


def test_ffmpeg_rejects_invalid_chunk_size(tmp_path: Path) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    with pytest.raises(ValueError):
        FFmpegAdapter(Store(source), Runner(), chunk_size=0)


@pytest.mark.parametrize(("returncode", "output"), [(1, b"bad"), (0, None), (0, b"")])
def test_ffmpeg_rejects_failed_missing_or_empty_output(
    tmp_path: Path, returncode: int, output: bytes | None
) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"source")
    content = FFmpegAdapter(Store(source), Runner(returncode=returncode, output=output)).process(
        artifact(source), FFmpegJob("out.mp4", "video/mp4", ("-c", "copy"), timedelta(seconds=1))
    )

    async def open_source() -> None:
        async with content.open():
            pass

    with pytest.raises(UnsupportedInputError):
        asyncio.run(open_source())


class DownloadRunner(Runner):
    def __init__(
        self,
        outputs: tuple[tuple[str, bytes], ...],
        returncode: int = 0,
        lines: tuple[bytes, ...] = (),
        stderr: bytes = b"",
    ) -> None:
        super().__init__(returncode=returncode)
        self.outputs = outputs
        self.lines = lines
        self.stderr = stderr

    async def run(self, request):
        self.calls.append(request)
        template = Path(request.argv[request.argv.index("--output") + 1])
        for suffix, content in self.outputs:
            template.with_name(f"Original title [source].{suffix}").write_bytes(content)
        if request.stdout_line_handler is not None:
            for line in self.lines:
                await request.stdout_line_handler(line)
        return ProcessResult(request.argv, self.returncode, b"", self.stderr)


class EmbeddedAudioDownloadRunner:
    def __init__(self) -> None:
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        if len(self.calls) == 1:
            return ProcessResult(request.argv, 1, b"", b"Unsupported URL")
        template = Path(request.argv[request.argv.index("--output") + 1])
        template.with_name("song [source].mp3").write_bytes(b"audio")
        return ProcessResult(request.argv, 0, b"", b"")


class PlaylistDownloadRunner:
    def __init__(self, entries: tuple[tuple[str, bytes], ...]) -> None:
        self.entries = entries
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        if "--dump-single-json" in request.argv:
            payload = {
                "title": "Road Trip / 2026",
                "entries": [
                    {"id": str(index), "title": title}
                    for index, (title, _) in enumerate(self.entries, 1)
                ],
            }
            return ProcessResult(request.argv, 0, json.dumps(payload).encode(), b"")
        template = Path(request.argv[request.argv.index("--output") + 1])
        for index, (title, content) in enumerate(self.entries, 1):
            output = template.parent / f"{index:03d} - {title} [id{index}].mp3"
            output.write_bytes(content)
        return ProcessResult(request.argv, 0, b"", b"")


class TrimDownloadRunner:
    def __init__(
        self,
        *,
        probe_stdout: bytes = b'{"format":{"duration":"30.0"}}',
        probe_returncode: int = 0,
        ffmpeg_returncode: int = 0,
        write_trimmed: bool = True,
    ) -> None:
        self.probe_stdout = probe_stdout
        self.probe_returncode = probe_returncode
        self.ffmpeg_returncode = ffmpeg_returncode
        self.write_trimmed = write_trimmed
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        executable = request.argv[0]
        if executable == "diva-ytdlp":
            template = Path(request.argv[request.argv.index("--output") + 1])
            template.with_name("Original title [source].mp4").write_bytes(b"source")
            return ProcessResult(request.argv, 0, b"", b"")
        if executable == "ffprobe":
            return ProcessResult(
                request.argv,
                self.probe_returncode,
                self.probe_stdout,
                b"probe failed",
            )
        if self.write_trimmed:
            Path(request.argv[-1]).write_bytes(b"trimmed")
        return ProcessResult(request.argv, self.ffmpeg_returncode, b"", b"trim failed")


def job(**overrides) -> DownloadJob:
    values = {
        "url": "https://example.com/watch",
        "kind": MediaKind.VIDEO,
        "output_filename": "video.mp4",
        "max_items": 1,
        "max_bytes": 20,
        "timeout": timedelta(seconds=5),
    }
    values.update(overrides)
    return DownloadJob(**values)


def test_ytdlp_builds_bounded_video_and_audio_commands() -> None:
    async def consume(source) -> tuple[str, str, bytes]:
        async with source.open() as incoming:
            return (
                incoming.filename,
                incoming.declared_mime_type or "",
                b"".join([part async for part in incoming.chunks]),
            )

    video_runner = DownloadRunner((("mp4", b"video"),))
    video = YtDlpAdapter(video_runner, resolver=Resolver()).download(job())
    assert asyncio.run(consume(video)) == (
        "Original title [source].mp4",
        "video/mp4",
        b"video",
    )
    assert "--no-playlist" in video_runner.calls[0].argv
    assert "--max-downloads" not in video_runner.calls[0].argv
    assert "--no-progress" not in video_runner.calls[0].argv
    assert (
        video_runner.calls[0].argv[video_runner.calls[0].argv.index("--progress-template") + 1]
        == "download:download:%(progress.downloaded_bytes)s/"
        "%(progress.total_bytes,progress.total_bytes_estimate)s"
    )
    assert (
        video_runner.calls[0].argv[video_runner.calls[0].argv.index("--js-runtimes") + 1] == "deno"
    )
    assert (
        "%(title,fulltitle,id|media)"
        in video_runner.calls[0].argv[video_runner.calls[0].argv.index("--output") + 1]
    )
    assert "--windows-filenames" in video_runner.calls[0].argv

    audio_runner = DownloadRunner((("mp3", b"audio"),))
    audio = YtDlpAdapter(audio_runner, resolver=Resolver()).download(job(kind=MediaKind.AUDIO))
    assert asyncio.run(consume(audio)) == (
        "Original title [source].mp3",
        "audio/mpeg",
        b"audio",
    )
    assert "--extract-audio" in audio_runner.calls[0].argv
    assert "--embed-metadata" in audio_runner.calls[0].argv
    assert (
        "%(track,title,fulltitle,id|media)"
        in audio_runner.calls[0].argv[audio_runner.calls[0].argv.index("--output") + 1]
    )


def test_ytdlp_downloads_complete_audio_playlist_as_ordered_zip() -> None:
    runner = PlaylistDownloadRunner((("First", b"one"), ("Second", b"two")))
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(
            kind=MediaKind.AUDIO,
            output_filename="playlist.zip",
            max_items=10,
            max_bytes=1_000,
            audio_bitrate_kbps=192,
        )
    )

    async def consume() -> tuple[str, str, bytes]:
        async with source.open() as incoming:
            return (
                incoming.filename,
                incoming.declared_mime_type or "",
                b"".join([part async for part in incoming.chunks]),
            )

    filename, mime_type, content = asyncio.run(consume())
    assert filename == "Road Trip 2026 - playlist.zip"
    assert mime_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.namelist() == [
            "001 - First.mp3",
            "002 - Second.mp3",
        ]
        assert archive.read("001 - First.mp3") == b"one"
    assert "--flat-playlist" in runner.calls[0].argv
    assert "--yes-playlist" in runner.calls[1].argv
    playlist_template = runner.calls[1].argv[runner.calls[1].argv.index("--output") + 1]
    assert "%(track,title,fulltitle,id|media)" in playlist_template


def test_ytdlp_playlist_prefers_original_track_names_over_generic_titles() -> None:
    class OriginalNamesRunner(PlaylistDownloadRunner):
        async def run(self, request):
            if "--dump-single-json" in request.argv:
                payload = {
                    "title": "Album",
                    "entries": [
                        {
                            "id": "1",
                            "title": "Дорожка 1",
                            "track": "Настоящее название",
                        },
                        {
                            "id": "2",
                            "title": "Track 2",
                            "url": "https://cdn.example.com/music/Second%20Song.mp3",
                        },
                    ],
                }
                self.calls.append(request)
                return ProcessResult(request.argv, 0, json.dumps(payload).encode(), b"")
            return await super().run(request)

    runner = OriginalNamesRunner((("Дорожка 1", b"one"), ("Track 2", b"two")))
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(
            kind=MediaKind.AUDIO,
            output_filename="playlist.zip",
            max_items=10,
            max_bytes=1_000,
            audio_bitrate_kbps=192,
        )
    )

    async def consume() -> bytes:
        async with source.open() as incoming:
            return b"".join([part async for part in incoming.chunks])

    with zipfile.ZipFile(io.BytesIO(asyncio.run(consume()))) as archive:
        assert archive.namelist() == [
            "001 - Настоящее название.mp3",
            "002 - Second Song.mp3",
        ]


def test_ytdlp_rejects_playlist_larger_than_supported_boundary() -> None:
    runner = PlaylistDownloadRunner(tuple((f"Track {index}", b"x") for index in range(11)))
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(
            kind=MediaKind.AUDIO,
            output_filename="playlist.zip",
            max_items=10,
            max_bytes=1_000,
            audio_bitrate_kbps=192,
        )
    )

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(LimitExceededError, match="more than 10"):
        asyncio.run(open_source())
    assert len(runner.calls) == 1


def test_ytdlp_applies_selected_quality_retries_and_proxy() -> None:
    async def consume(source) -> None:
        async with source.open() as incoming:
            _ = b"".join([part async for part in incoming.chunks])

    video_runner = DownloadRunner((("mp4", b"video"),))
    video = YtDlpAdapter(
        video_runner,
        resolver=Resolver(),
        proxy_url="http://127.0.0.1:10811",
        concurrent_fragments=6,
        external_downloader="aria2c",
    ).download(job(video_height=480))
    asyncio.run(consume(video))
    argv = video_runner.calls[0].argv
    selector = argv[argv.index("--format") + 1]
    assert "height<=480" in selector
    assert argv[argv.index("--proxy") + 1] == "http://127.0.0.1:10811"
    assert argv[argv.index("--retries") + 1] == "5"
    assert argv[argv.index("--fragment-retries") + 1] == "5"
    assert argv[argv.index("--concurrent-fragments") + 1] == "6"
    assert argv[argv.index("--external-downloader") + 1] == "aria2c"

    audio_runner = DownloadRunner((("mp3", b"audio"),))
    audio = YtDlpAdapter(audio_runner, resolver=Resolver()).download(
        job(kind=MediaKind.AUDIO, audio_bitrate_kbps=320)
    )
    asyncio.run(consume(audio))
    audio_argv = audio_runner.calls[0].argv
    assert audio_argv[audio_argv.index("--audio-quality") + 1] == "320K"


def test_tiktok_10231_retries_download_directly_only_once() -> None:
    class ProxyFailureRunner:
        def __init__(self) -> None:
            self.calls = []

        async def run(self, request):
            self.calls.append(request)
            if len(self.calls) == 1:
                template = Path(request.argv[request.argv.index("--output") + 1])
                template.with_name("partial.part").write_bytes(b"partial")
                return ProcessResult(
                    request.argv, 1, b"", b"Video not available, status code 10231"
                )
            template = Path(request.argv[request.argv.index("--output") + 1])
            template.with_name("Track [source].mp4").write_bytes(b"video")
            return ProcessResult(request.argv, 0, b"", b"")

    runner = ProxyFailureRunner()
    source = YtDlpAdapter(runner, resolver=Resolver(), proxy_url="http://proxy:1080").download(
        job(url="https://vt.tiktok.com/ZSt8rqemc/")
    )

    async def consume() -> bytes:
        async with source.open() as incoming:
            return b"".join([part async for part in incoming.chunks])

    assert asyncio.run(consume()) == b"video"
    assert len(runner.calls) == 2
    assert "--proxy" in runner.calls[0].argv
    assert "--proxy" not in runner.calls[1].argv


@pytest.mark.parametrize("url", ["https://example.com/video", "https://tiktok.com.evil.example/v"])
def test_tiktok_proxy_fallback_does_not_apply_to_other_hosts(url: str) -> None:
    runner = DownloadRunner((), returncode=1, stderr=b"status code 10231")
    source = YtDlpAdapter(runner, resolver=Resolver(), proxy_url="http://proxy:1080").download(
        job(url=url)
    )

    async def consume() -> None:
        async with source.open():
            pass

    with pytest.raises(TemporaryUnavailableError):
        asyncio.run(consume())
    assert len(runner.calls) == 1


def test_ytdlp_sends_youtube_cookies_only_for_youtube_media() -> None:
    async def consume(source) -> None:
        async with source.open() as incoming:
            _ = b"".join([part async for part in incoming.chunks])

    cookie_file = Path("/private/youtube-cookies.txt")
    for url, expected in (
        ("https://m.youtube.com/watch?v=abc", True),
        ("https://youtu.be/abc", True),
        ("https://example.com/video", False),
        ("https://youtube.com.evil.example/video", False),
    ):
        runner = DownloadRunner((("mp4", b"video"),))
        source = YtDlpAdapter(
            runner,
            resolver=Resolver(),
            youtube_cookies_file=cookie_file,
        ).download(job(url=url))
        asyncio.run(consume(source))
        argv = runner.calls[0].argv
        assert ("--cookies" in argv) is expected
        if expected:
            assert argv[argv.index("--cookies") + 1] == str(cookie_file)


def test_ytdlp_sends_youtube_cookies_for_playlist_lookup_and_download() -> None:
    runner = PlaylistDownloadRunner((("First", b"one"), ("Second", b"two")))
    source = YtDlpAdapter(
        runner,
        resolver=Resolver(),
        youtube_cookies_file=Path("/private/youtube-cookies.txt"),
    ).download(
        job(
            url="https://www.youtube.com/playlist?list=example",
            kind=MediaKind.AUDIO,
            output_filename="playlist.zip",
            max_items=10,
            max_bytes=1_000,
        )
    )

    async def consume() -> None:
        async with source.open() as incoming:
            _ = b"".join([part async for part in incoming.chunks])

    asyncio.run(consume())
    assert len(runner.calls) == 2
    assert all("--cookies" in call.argv for call in runner.calls)


def test_ytdlp_falls_back_to_embedded_page_audio() -> None:
    runner = EmbeddedAudioDownloadRunner()

    async def resolve(url: str) -> EmbeddedAudio:
        assert url == "https://example.com/watch"
        return EmbeddedAudio(
            "https://cdn.example.com/media/song.mp3",
            '  Original / Song: "Live"  ',
        )

    source = YtDlpAdapter(
        runner,  # type: ignore[arg-type]
        resolver=Resolver(),
        embedded_audio_resolver=resolve,
    ).download(job(kind=MediaKind.AUDIO, output_filename="audio.mp3"))

    async def consume() -> tuple[str, bytes]:
        async with source.open() as incoming:
            return incoming.filename, b"".join([part async for part in incoming.chunks])

    assert asyncio.run(consume()) == ("Original Song Live.mp3", b"audio")
    assert len(runner.calls) == 2
    fallback_argv = runner.calls[1].argv
    assert fallback_argv[-1] == "https://cdn.example.com/media/song.mp3"
    assert fallback_argv[fallback_argv.index("--referer") + 1] == "https://example.com/watch"


def test_embedded_audio_parser_prioritizes_explicit_audio_attributes() -> None:
    parser = _EmbeddedAudioParser("https://music.example.com/tracks/42")
    parser.feed(
        """
        <div data-audio-file="/media/main.mp3"></div>
        <audio src="https://cdn.example.com/preview.ogg"></audio>
        <meta property="og:audio" content="//cdn.example.com/social.m4a">
        <title>Fallback song title</title>
        <meta property="og:title" content="Original song title">
        <img data-audio-file="javascript:alert(1)">
        <div data-audio-file="https://user:password@example.com/private.mp3"></div>
        """
    )

    assert parser.candidates == [
        "https://music.example.com/media/main.mp3",
        "https://cdn.example.com/preview.ogg",
        "https://cdn.example.com/social.m4a",
    ]
    assert parser.title == "Original song title"


def test_ytdlp_normalizes_byte_progress() -> None:
    runner = DownloadRunner(
        (("mp4", b"video"),),
        lines=(
            b"other",
            b"download:missing",
            b"download:bad/10",
            b"download:1/0",
            b"download:5/10",
        ),
    )
    reports = []

    async def progress(value) -> None:
        reports.append(value)

    source = YtDlpAdapter(runner, resolver=Resolver()).download(job(), progress=progress)

    async def consume() -> None:
        async with source.open() as incoming:
            _ = b"".join([part async for part in incoming.chunks])

    asyncio.run(consume())
    assert len(reports) == 1
    assert reports[0].fraction == 0.5
    assert reports[0].unit.value == "bytes"


def test_ytdlp_trims_downloaded_video_with_bounded_ffmpeg_command() -> None:
    runner = TrimDownloadRunner()
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(max_bytes=100, time_range=TimeRange(5_000, 12_000))
    )

    async def consume() -> tuple[str, str, bytes]:
        async with source.open() as incoming:
            return (
                incoming.filename,
                incoming.declared_mime_type or "",
                b"".join([part async for part in incoming.chunks]),
            )

    assert asyncio.run(consume()) == (
        "Original title [source]-trimmed.mp4",
        "video/mp4",
        b"trimmed",
    )
    assert [call.argv[0] for call in runner.calls] == ["diva-ytdlp", "ffprobe", "ffmpeg"]
    ffmpeg = runner.calls[2].argv
    assert ffmpeg[ffmpeg.index("-ss") + 1] == "5.000"
    assert ffmpeg[ffmpeg.index("-t") + 1] == "7.000"
    assert "+faststart" in ffmpeg


def test_ytdlp_trims_downloaded_audio_with_selected_bitrate() -> None:
    runner = TrimDownloadRunner()
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(
            kind=MediaKind.AUDIO,
            output_filename="audio.mp3",
            audio_bitrate_kbps=320,
            max_bytes=100,
            time_range=TimeRange(5_000, 12_000),
        )
    )

    async def consume() -> tuple[str, str, bytes]:
        async with source.open() as incoming:
            return (
                incoming.filename,
                incoming.declared_mime_type or "",
                b"".join([part async for part in incoming.chunks]),
            )

    assert asyncio.run(consume()) == (
        "Original title [source]-trimmed.mp3",
        "audio/mpeg",
        b"trimmed",
    )
    ffmpeg = runner.calls[2].argv
    assert "0:a:0" in ffmpeg
    assert ffmpeg[ffmpeg.index("-b:a") + 1] == "320k"
    assert "+faststart" not in ffmpeg


@pytest.mark.parametrize(
    ("runner", "time_range", "error"),
    [
        (TrimDownloadRunner(probe_returncode=1), TimeRange(0, 1_000), UnsupportedInputError),
        (TrimDownloadRunner(probe_stdout=b"bad"), TimeRange(0, 1_000), UnsupportedInputError),
        (
            TrimDownloadRunner(probe_stdout=b'{"format":{"duration":"0"}}'),
            TimeRange(0, 1_000),
            UnsupportedInputError,
        ),
        (TrimDownloadRunner(), TimeRange(20_000, 31_000), ValidationError),
        (
            TrimDownloadRunner(ffmpeg_returncode=1),
            TimeRange(1_000, 2_000),
            UnsupportedInputError,
        ),
        (
            TrimDownloadRunner(write_trimmed=False),
            TimeRange(1_000, 2_000),
            UnsupportedInputError,
        ),
    ],
)
def test_ytdlp_rejects_invalid_trim_results(runner, time_range, error) -> None:
    source = YtDlpAdapter(runner, resolver=Resolver()).download(
        job(max_bytes=100, time_range=time_range)
    )

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(error):
        asyncio.run(open_source())


def test_ytdlp_enforces_playlist_and_output_limits() -> None:
    adapter = YtDlpAdapter(DownloadRunner(()), resolver=Resolver(), max_playlist_items=2)
    with pytest.raises(LimitExceededError):
        adapter.download(job(max_items=3))
    with pytest.raises(ValidationError):
        YtDlpAdapter(DownloadRunner(()), max_playlist_items=0)
    with pytest.raises(ValidationError):
        YtDlpAdapter(DownloadRunner(()), chunk_size=0)
    with pytest.raises(ValidationError):
        YtDlpAdapter(DownloadRunner(()), concurrent_fragments=0)
    with pytest.raises(ValidationError):
        YtDlpAdapter(DownloadRunner(()), javascript_runtime="")


@pytest.mark.parametrize(
    ("current_job", "outputs", "returncode", "error"),
    [
        (job(url="file:///tmp/a"), (), 0, ValidationError),
        (job(), (), 1, TemporaryUnavailableError),
        (job(), (), 0, LimitExceededError),
        (job(), (("mp4", b""),), 0, TemporaryUnavailableError),
        (job(max_bytes=2), (("mp4", b"large"),), 0, LimitExceededError),
        (job(), (("mp4", b"one"), ("webm", b"two")), 0, LimitExceededError),
    ],
)
def test_ytdlp_rejects_unsafe_or_invalid_results(current_job, outputs, returncode, error) -> None:
    source = YtDlpAdapter(DownloadRunner(outputs, returncode), resolver=Resolver()).download(
        current_job
    )

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(error):
        asyncio.run(open_source())


@pytest.mark.parametrize(
    "stderr",
    [
        b"ERROR: [youtube] id: Video unavailable",
        b"ERROR: This video is not available in your country",
        b"ERROR: It was blocked due to the claimed content by SME",
        b"ERROR: Private video",
    ],
)
def test_ytdlp_treats_source_unavailable_as_permanent(stderr: bytes) -> None:
    source = YtDlpAdapter(
        DownloadRunner((), returncode=1, stderr=stderr),
        resolver=Resolver(),
        embedded_audio_resolver=lambda _url: asyncio.sleep(0, result=None),
    ).download(job(kind=MediaKind.AUDIO))

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(MediaUnavailableError):
        asyncio.run(open_source())


@pytest.mark.parametrize(
    ("stderr", "error"),
    [
        (
            b"ERROR: [youtube] id: Sign in to confirm you're not a bot",
            MediaVerificationRequiredError,
        ),
        (
            b"ERROR: [youtube] id: This video is not available in your country",
            MediaRegionRestrictedError,
        ),
    ],
)
def test_ytdlp_distinguishes_verification_from_region(
    stderr: bytes,
    error: type[Exception],
) -> None:
    source = YtDlpAdapter(
        DownloadRunner((), returncode=1, stderr=stderr),
        resolver=Resolver(),
        embedded_audio_resolver=lambda _url: asyncio.sleep(0, result=None),
    ).download(job(kind=MediaKind.AUDIO))

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(error):
        asyncio.run(open_source())


def test_ytdlp_does_not_request_embedded_audio_after_verification() -> None:
    async def resolve_embedded_audio(_url: str) -> None:
        pytest.fail("A human verification response should end the download.")

    source = YtDlpAdapter(
        DownloadRunner(
            (),
            returncode=1,
            stderr="ERROR: [Rutube] Sign in to confirm you\u2019re not a robot".encode(),
        ),
        resolver=Resolver(),
        embedded_audio_resolver=resolve_embedded_audio,
    ).download(job(kind=MediaKind.AUDIO, url="https://rutube.ru/video/example/"))

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(MediaVerificationRequiredError):
        asyncio.run(open_source())


@pytest.mark.parametrize(
    ("url", "addresses"),
    [
        ("https://user:pass@example.com/a", ("93.184.216.34",)),
        ("https://example.com:bad/a", ("93.184.216.34",)),
        ("https://example.com:8443/a", ("93.184.216.34",)),
        ("https://example.com/a", ()),
        ("https://example.com/a", ("127.0.0.1",)),
    ],
)
def test_ytdlp_rejects_credentials_ports_and_non_public_dns(
    url: str, addresses: tuple[str, ...]
) -> None:
    source = YtDlpAdapter(DownloadRunner(()), resolver=Resolver(addresses)).download(job(url=url))

    async def open_source() -> None:
        async with source.open():
            pass

    with pytest.raises(ValidationError):
        asyncio.run(open_source())
