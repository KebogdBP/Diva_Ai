from __future__ import annotations

import json

import yt_dlp

from diva.infrastructure.media.ytdlp_runtime import (
    install_vk_subtitle_metadata_workaround,
)


def test_vk_extractor_accepts_inline_subtitle_without_title() -> None:
    install_vk_subtitle_metadata_workaround()
    player_json = json.dumps(
        {
            "params": [
                {
                    "subs": [
                        {
                            "lang": "ru",
                            "title": None,
                            "url": "https://example.com/subtitle.srt",
                        }
                    ]
                }
            ]
        }
    )

    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        extractor = ydl.get_info_extractor("VK")
        parsed = extractor._parse_json(player_json, "video-id")

    assert parsed["params"][0]["subs"][0]["title"] == ".srt"


def test_vk_extractor_accepts_nested_payload_subtitle_without_title() -> None:
    install_vk_subtitle_metadata_workaround()
    payload = {
        "payload": [
            "0",
            [
                "html",
                {
                    "player": {
                        "params": [
                            {
                                "subs": [
                                    {
                                        "lang": "ru",
                                        "title": None,
                                        "url": "https://example.com/subtitle.srt",
                                    }
                                ]
                            }
                        ]
                    }
                },
            ],
        ]
    }

    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        extractor = ydl.get_info_extractor("VK")
        extractor._download_json_handle = lambda *args, **kwargs: (payload, None)
        parsed = extractor._download_json("https://vk.com/al_video.php", "video-id")

    subtitle = parsed["payload"][1][1]["player"]["params"][0]["subs"][0]
    assert subtitle["title"] == ".srt"


def test_vk_workaround_does_not_change_other_extractors() -> None:
    install_vk_subtitle_metadata_workaround()
    player_json = json.dumps({"params": [{"subs": [{"title": None}]}]})

    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        extractor = ydl.get_info_extractor("Youtube")
        parsed = extractor._parse_json(player_json, "video-id")

    assert parsed["params"][0]["subs"][0]["title"] is None
