"""DIVA-owned yt-dlp launcher with narrowly scoped extractor workarounds."""

from __future__ import annotations

from collections.abc import Callable

import yt_dlp  # type: ignore[import-untyped]
from yt_dlp.extractor.common import InfoExtractor  # type: ignore[import-untyped]


def normalize_vk_player_metadata(value: object) -> object:
    """Repair unnamed optional VK subtitles without changing media formats.

    Some VK responses contain ``{"title": null}`` in an optional subtitle
    entry.  The upstream VK extractor calls ``split`` on that value before it
    returns the otherwise valid video and audio formats.  A neutral subtitle
    filename keeps extension detection safe and lets extraction continue.
    """
    if isinstance(value, list):
        for item in value:
            normalize_vk_player_metadata(item)
        return value
    if not isinstance(value, dict):
        return value

    params = value.get("params")
    if isinstance(params, list) and params and isinstance(params[0], dict):
        subtitles = params[0].get("subs")
        if isinstance(subtitles, list):
            for subtitle in subtitles:
                if isinstance(subtitle, dict) and not subtitle.get("title"):
                    subtitle["title"] = ".srt"

    # The VK player can be inline JSON or nested in the al_video.php payload.
    for item in value.values():
        normalize_vk_player_metadata(item)
    return value


def install_vk_subtitle_metadata_workaround() -> None:
    """Install the workaround once and only for the VK extractor."""
    marker = "_diva_handles_unnamed_vk_subtitles"
    if getattr(InfoExtractor, marker, False):
        return

    original_parse_json: Callable[..., object] = InfoExtractor._parse_json
    original_download_json: Callable[..., object] = InfoExtractor._download_json

    def parse_json_with_safe_subtitles(
        extractor: InfoExtractor,
        *args: object,
        **kwargs: object,
    ) -> object:
        value = original_parse_json(extractor, *args, **kwargs)
        if extractor.ie_key() == "VK":
            return normalize_vk_player_metadata(value)
        return value

    def download_json_with_safe_subtitles(
        extractor: InfoExtractor,
        *args: object,
        **kwargs: object,
    ) -> object:
        value = original_download_json(extractor, *args, **kwargs)
        if extractor.ie_key() == "VK":
            return normalize_vk_player_metadata(value)
        return value

    setattr(InfoExtractor, "_parse_json", parse_json_with_safe_subtitles)
    setattr(InfoExtractor, "_download_json", download_json_with_safe_subtitles)
    setattr(InfoExtractor, marker, True)


def main() -> None:
    """Run yt-dlp after installing DIVA's extractor compatibility fixes."""
    install_vk_subtitle_metadata_workaround()
    yt_dlp.main()
