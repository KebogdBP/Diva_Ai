from __future__ import annotations

import pytest

from diva.core.errors import ValidationError
from diva.core.media import MediaInfo, MediaProgress, TimeRange


def test_time_range_exposes_duration() -> None:
    assert TimeRange(100, 350).duration_ms == 250


@pytest.mark.parametrize(("start", "end"), [(-1, 2), (0, 0), (2, 1), (True, 2), (0, True)])
def test_time_range_rejects_invalid_boundaries(start: int, end: int) -> None:
    with pytest.raises(ValidationError):
        TimeRange(start, end)


def test_media_info_accepts_absent_streams() -> None:
    info = MediaInfo(0, "mp3", 0)
    assert info.video_codec is None


@pytest.mark.parametrize(
    "values",
    [
        {"duration_ms": -1},
        {"duration_ms": True},
        {"size_bytes": -1},
        {"size_bytes": True},
        {"format_name": " "},
        {"width": 0},
        {"width": True},
        {"height": -1},
        {"sample_rate_hz": 0},
        {"channels": 0},
    ],
)
def test_media_info_rejects_invalid_values(values: dict[str, object]) -> None:
    defaults: dict[str, object] = {"duration_ms": 1, "format_name": "mp4", "size_bytes": 1}
    with pytest.raises(ValidationError):
        MediaInfo(**(defaults | values))  # type: ignore[arg-type]


def test_progress_normalizes_and_caps_fraction() -> None:
    assert MediaProgress(25, 100).fraction == 0.25
    assert MediaProgress(200, 100).fraction == 1.0


@pytest.mark.parametrize(("completed", "total"), [(-1, 1), (0, 0), (True, 1), (0, True)])
def test_progress_rejects_invalid_values(completed: int, total: int) -> None:
    with pytest.raises(ValidationError):
        MediaProgress(completed, total)
