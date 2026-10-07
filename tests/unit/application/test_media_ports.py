from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from diva.application.ports.media import DownloadJob, FFmpegJob
from diva.application.ports.processes import ProcessRequest
from diva.core.errors import ValidationError
from diva.core.media import MediaKind, TimeRange


@pytest.mark.parametrize(
    "overrides",
    [
        {"output_filename": "../x.mp4"},
        {"output_mime_type": "invalid"},
        {"output_arguments": ()},
        {"output_arguments": ("",)},
        {"output_arguments": ("bad\x00arg",)},
        {"timeout": timedelta(0)},
        {"expected_duration_ms": 0},
    ],
)
def test_ffmpeg_job_rejects_invalid_contract(overrides: dict[str, object]) -> None:
    values: dict[str, object] = {
        "output_filename": "x.mp4",
        "output_mime_type": "video/mp4",
        "output_arguments": ("-c:v", "libx264"),
        "timeout": timedelta(seconds=1),
    }
    with pytest.raises(ValidationError):
        FFmpegJob(**(values | overrides))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"url": " "},
        {"output_filename": "bad/name"},
        {"max_items": 0},
        {"max_bytes": 0},
        {"timeout": timedelta(0)},
        {"video_height": 360},
        {"audio_bitrate_kbps": 192},
    ],
)
def test_download_job_rejects_invalid_contract(overrides: dict[str, object]) -> None:
    values: dict[str, object] = {
        "url": "https://example.com/video",
        "kind": MediaKind.VIDEO,
        "output_filename": "video.mp4",
        "max_items": 1,
        "max_bytes": 10,
        "timeout": timedelta(seconds=1),
    }
    with pytest.raises(ValidationError):
        DownloadJob(**(values | overrides))  # type: ignore[arg-type]


@pytest.mark.parametrize("bitrate", [64, 256, 321])
def test_audio_download_job_rejects_unsupported_bitrate(bitrate: int) -> None:
    with pytest.raises(ValidationError):
        DownloadJob(
            "https://example.com/audio",
            MediaKind.AUDIO,
            "audio.mp3",
            1,
            10,
            timedelta(seconds=1),
            audio_bitrate_kbps=bitrate,
        )


def test_audio_download_job_accepts_trim_range() -> None:
    selected_range = TimeRange(0, 1_000)
    current = DownloadJob(
        "https://example.com/audio",
        MediaKind.AUDIO,
        "audio.mp3",
        1,
        10,
        timedelta(seconds=1),
        audio_bitrate_kbps=192,
        time_range=selected_range,
    )
    assert current.time_range == selected_range


def test_playlist_download_rejects_a_trim_range() -> None:
    with pytest.raises(ValidationError, match="playlist downloads"):
        DownloadJob(
            "https://example.com/playlist",
            MediaKind.AUDIO,
            "playlist.zip",
            10,
            100,
            timedelta(seconds=1),
            audio_bitrate_kbps=192,
            time_range=TimeRange(0, 1_000),
        )


def test_process_request_accepts_typed_cwd() -> None:
    request = ProcessRequest(("tool", "arg"), timedelta(seconds=1), Path("work"))
    assert request.cwd == Path("work")


@pytest.mark.parametrize(
    "overrides",
    [
        {"argv": ()},
        {"argv": ("tool", "")},
        {"argv": ("tool", "bad\x00arg")},
        {"timeout": timedelta(0)},
        {"stdout_limit_bytes": 0},
        {"stderr_limit_bytes": 0},
    ],
)
def test_process_request_rejects_unsafe_values(overrides: dict[str, object]) -> None:
    values: dict[str, object] = {
        "argv": ("tool",),
        "timeout": timedelta(seconds=1),
    }
    with pytest.raises(ValidationError):
        ProcessRequest(**(values | overrides))  # type: ignore[arg-type]
