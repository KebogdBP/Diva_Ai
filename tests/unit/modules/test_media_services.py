from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import MediaFormat, MediaInfo, MediaKind, TimeRange
from diva.modules.audio.manifest import audio_capabilities
from diva.modules.audio.service import (
    AudioConvertCommand,
    AudioCoverCommand,
    AudioDownloadCommand,
    AudioExtractCommand,
    AudioService,
    AudioTrimCommand,
)
from diva.modules.video.manifest import video_capabilities
from diva.modules.video.service import (
    VideoConvertCommand,
    VideoCoverCommand,
    VideoDownloadCommand,
    VideoGifCommand,
    VideoService,
    VideoTrimCommand,
)


def artifact(kind: ArtifactKind) -> Artifact:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("00000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000002")),
        UserId(1),
        kind,
        ArtifactRole.INPUT,
        "workspaces/1/op/artifacts/item",
        "input.bin",
        "video/mp4" if kind is ArtifactKind.VIDEO else "audio/mpeg",
        10,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


class Probe:
    def __init__(self, duration_ms: int = 60_000) -> None:
        self.info = MediaInfo(duration_ms, "mov,mp4", 10, "h264", "aac", 320, 240, 48000, 2)
        self.calls = []

    async def inspect(self, item):
        self.calls.append(item)
        return self.info


class Processor:
    def __init__(self) -> None:
        self.calls = []

    def process(self, item, job, *, progress=None):
        self.calls.append((item, job, progress))
        return SimpleNamespace(job=job)

    def attach_cover(self, media, cover, job, *, progress=None):
        self.calls.append((media, cover, job, progress))
        return SimpleNamespace(job=job)


class Downloader:
    def __init__(self) -> None:
        self.calls = []

    def download(self, job, *, progress=None):
        self.calls.append((job, progress))
        return SimpleNamespace(job=job)


def services(duration_ms: int = 60_000):
    probe = Probe(duration_ms)
    processor = Processor()
    downloader = Downloader()
    return (
        VideoService(probe, processor, downloader, processor),
        AudioService(probe, processor, downloader, processor),
        probe,
        processor,
        downloader,
    )


def test_manifests_register_all_capabilities_and_flags() -> None:
    video = video_capabilities(enabled=False)
    audio = audio_capabilities(enabled=True)
    assert {item.id for item in video} == {
        "video.inspect",
        "video.download",
        "video.convert",
        "video.trim",
        "video.gif",
    }
    assert {item.id for item in audio} == {
        "audio.inspect",
        "audio.download",
        "audio.extract_from_video",
        "audio.convert",
        "audio.compress",
        "audio.trim",
    }
    assert not any(item.enabled for item in video)
    assert all(item.enabled for item in audio)


def test_video_inspect_and_download_map_to_ports() -> None:
    video, _, probe, _, downloader = services()
    item = artifact(ArtifactKind.VIDEO)
    assert asyncio.run(video.inspect(item)) is probe.info
    source = video.download(VideoDownloadCommand("https://example.com/v", 100, 10))
    assert source.job.kind is MediaKind.VIDEO
    assert downloader.calls[0][0].max_items == 10

    trimmed = video.download(
        VideoDownloadCommand(
            "https://example.com/v",
            100,
            time_range=TimeRange(1_000, 2_000),
        )
    )
    assert trimmed.job.time_range == TimeRange(1_000, 2_000)


@pytest.mark.parametrize("items", [0, 11])
def test_video_download_enforces_playlist_limit(items: int) -> None:
    video, *_ = services()
    with pytest.raises(LimitExceededError):
        video.download(VideoDownloadCommand("https://example.com", 10, items))


def test_video_download_rejects_trim_longer_than_two_hours() -> None:
    video, *_ = services()
    with pytest.raises(LimitExceededError):
        video.download(
            VideoDownloadCommand(
                "https://example.com",
                10,
                time_range=TimeRange(0, 2 * 60 * 60 * 1000 + 1),
            )
        )


@pytest.mark.parametrize(
    "target", [MediaFormat.MP4, MediaFormat.WEBM, MediaFormat.MOV, MediaFormat.MKV]
)
def test_video_convert_builds_explicit_command(target: MediaFormat) -> None:
    video, _, _, processor, _ = services()
    source = asyncio.run(
        video.convert(VideoConvertCommand(artifact(ArtifactKind.VIDEO), target, 720, 30))
    )
    assert source.job.output_filename == f"input.{target}"
    assert "scale=-2:720" in source.job.output_arguments
    assert processor.calls


@pytest.mark.parametrize(
    "command",
    [
        VideoConvertCommand(artifact(ArtifactKind.VIDEO), MediaFormat.MP3),
        VideoConvertCommand(artifact(ArtifactKind.VIDEO), MediaFormat.MP4, 143),
        VideoConvertCommand(artifact(ArtifactKind.VIDEO), MediaFormat.MP4, 2161),
        VideoConvertCommand(artifact(ArtifactKind.VIDEO), MediaFormat.MP4, crf=-1),
        VideoConvertCommand(artifact(ArtifactKind.VIDEO), MediaFormat.MP4, crf=52),
    ],
)
def test_video_convert_rejects_invalid_quality(command: VideoConvertCommand) -> None:
    video, *_ = services()
    with pytest.raises((LimitExceededError, UnsupportedInputError)):
        asyncio.run(video.convert(command))


def test_video_trim_and_gif_validate_duration_and_build_commands() -> None:
    video, *_ = services()
    item = artifact(ArtifactKind.VIDEO)
    trimmed = asyncio.run(video.trim(VideoTrimCommand(item, TimeRange(1_000, 3_000))))
    gif = asyncio.run(video.gif(VideoGifCommand(item, TimeRange(0, 5_000), 640, 15)))
    assert trimmed.job.output_filename == "video-trim.mp4"
    assert gif.job.output_mime_type == "image/gif"
    assert "fps=15" in gif.job.output_arguments[5]


@pytest.mark.parametrize("time_range", [TimeRange(0, 15_001), TimeRange(59_000, 61_000)])
def test_video_gif_rejects_duration_boundaries(time_range: TimeRange) -> None:
    video, *_ = services()
    with pytest.raises((LimitExceededError, ValidationError)):
        asyncio.run(video.gif(VideoGifCommand(artifact(ArtifactKind.VIDEO), time_range)))


@pytest.mark.parametrize(("width", "fps"), [(63, 12), (1281, 12), (480, 0), (480, 31)])
def test_video_gif_rejects_quality_boundaries(width: int, fps: int) -> None:
    video, *_ = services()
    with pytest.raises(LimitExceededError):
        asyncio.run(
            video.gif(VideoGifCommand(artifact(ArtifactKind.VIDEO), TimeRange(0, 1000), width, fps))
        )


def test_audio_operations_build_independent_commands() -> None:
    _, audio, probe, _, downloader = services()
    item = artifact(ArtifactKind.AUDIO)
    assert asyncio.run(audio.inspect(item)) is probe.info
    assert (
        audio.download(AudioDownloadCommand("https://example.com/a", 100)).job.kind
        is MediaKind.AUDIO
    )
    audio_trimmed_download = audio.download(
        AudioDownloadCommand(
            "https://example.com/a",
            100,
            bitrate_kbps=320,
            time_range=TimeRange(1_000, 3_000),
        )
    )
    assert audio_trimmed_download.job.time_range == TimeRange(1_000, 3_000)
    assert audio_trimmed_download.job.audio_bitrate_kbps == 320
    assert downloader.calls
    extracted = asyncio.run(
        audio.extract_from_video(AudioExtractCommand(artifact(ArtifactKind.VIDEO), 128))
    )
    converted = asyncio.run(audio.convert(AudioConvertCommand(item, MediaFormat.FLAC, 320)))
    compressed = asyncio.run(audio.compress(AudioConvertCommand(item, MediaFormat.MP3, 64)))
    trimmed = asyncio.run(audio.trim(AudioTrimCommand(item, TimeRange(0, 1000))))
    assert extracted.job.output_filename == "audio.mp3"
    assert "-b:a" not in converted.job.output_arguments
    assert "64k" in compressed.job.output_arguments
    assert trimmed.job.output_filename == "audio-trim.mp3"


def test_audio_and_video_embed_image_covers() -> None:
    video, audio, _, processor, _ = services()
    cover = artifact(ArtifactKind.IMAGE)
    audio_source = asyncio.run(
        audio.add_cover(AudioCoverCommand(artifact(ArtifactKind.AUDIO), cover))
    )
    video_source = asyncio.run(
        video.add_cover(VideoCoverCommand(artifact(ArtifactKind.VIDEO), cover))
    )

    assert audio_source.job.output_filename == "input-cover.mp3"
    assert "attached_pic" in audio_source.job.output_arguments
    assert video_source.job.output_filename == "input-cover.mp4"
    assert "attached_pic" in video_source.job.output_arguments
    assert len(processor.calls) == 2


def test_cover_processing_validates_image_and_configured_processor() -> None:
    probe = Probe()
    processor = Processor()
    downloader = Downloader()
    audio_item = artifact(ArtifactKind.AUDIO)
    video_item = artifact(ArtifactKind.VIDEO)
    image = artifact(ArtifactKind.IMAGE)

    with pytest.raises(UnsupportedInputError, match="image"):
        asyncio.run(
            AudioService(probe, processor, downloader, processor).add_cover(
                AudioCoverCommand(audio_item, video_item)
            )
        )
    with pytest.raises(UnsupportedInputError, match="unavailable"):
        asyncio.run(
            VideoService(probe, processor, downloader).add_cover(
                VideoCoverCommand(video_item, image)
            )
        )


@pytest.mark.parametrize("items", [0, 11])
def test_audio_download_enforces_playlist_limit(items: int) -> None:
    _, audio, *_ = services()
    with pytest.raises(LimitExceededError):
        audio.download(AudioDownloadCommand("https://example.com", 10, items))


def test_audio_download_rejects_trim_longer_than_two_hours() -> None:
    _, audio, *_ = services()
    with pytest.raises(LimitExceededError):
        audio.download(
            AudioDownloadCommand(
                "https://example.com",
                10,
                time_range=TimeRange(0, 2 * 60 * 60 * 1000 + 1),
            )
        )


@pytest.mark.parametrize("bitrate", [31, 321, True])
def test_audio_rejects_bitrate_boundaries(bitrate: int) -> None:
    _, audio, *_ = services()
    with pytest.raises(LimitExceededError):
        asyncio.run(
            audio.convert(
                AudioConvertCommand(artifact(ArtifactKind.AUDIO), MediaFormat.MP3, bitrate)
            )
        )


def test_audio_rejects_wrong_formats_and_kinds() -> None:
    video, audio, *_ = services()
    with pytest.raises(UnsupportedInputError):
        asyncio.run(video.inspect(artifact(ArtifactKind.AUDIO)))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(audio.inspect(artifact(ArtifactKind.VIDEO)))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(audio.extract_from_video(AudioExtractCommand(artifact(ArtifactKind.AUDIO))))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(
            audio.convert(AudioConvertCommand(artifact(ArtifactKind.AUDIO), MediaFormat.MP4))
        )
    with pytest.raises(UnsupportedInputError):
        asyncio.run(
            audio.compress(AudioConvertCommand(artifact(ArtifactKind.AUDIO), MediaFormat.FLAC))
        )


def test_audio_trim_rejects_too_long_and_outside_input() -> None:
    _, audio, *_ = services(duration_ms=5 * 60 * 60 * 1000)
    item = artifact(ArtifactKind.AUDIO)
    with pytest.raises(LimitExceededError):
        asyncio.run(audio.trim(AudioTrimCommand(item, TimeRange(0, 4 * 60 * 60 * 1000 + 1))))
    _, short_audio, *_ = services(duration_ms=1000)
    with pytest.raises(ValidationError):
        asyncio.run(short_audio.trim(AudioTrimCommand(item, TimeRange(0, 1001))))
