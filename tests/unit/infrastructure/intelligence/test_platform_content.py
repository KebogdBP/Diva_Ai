from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from diva.application.ports.processes import ProcessResult
from diva.core.errors import (
    MediaVerificationRequiredError,
    NotFoundError,
    TemporaryUnavailableError,
)
from diva.infrastructure.intelligence.platform_content import (
    YtDlpPlatformContentProvider,
    _select_subtitle,
)


class Resolver:
    async def resolve(self, host: str, port: int) -> tuple[str, ...]:
        return ("93.184.216.34",)


class Runner:
    def __init__(self, metadata: object, *, subtitle: bytes | None = None) -> None:
        self.metadata = metadata
        self.subtitle = subtitle
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        if "--dump-single-json" in request.argv:
            payload = (
                self.metadata
                if isinstance(self.metadata, bytes)
                else json.dumps(self.metadata).encode()
            )
            return ProcessResult(request.argv, 0, payload, b"")
        if self.subtitle is not None and request.cwd is not None:
            (request.cwd / "platform.ru.srt").write_bytes(self.subtitle)
        return ProcessResult(request.argv, 0, b"", b"")


def test_platform_subtitles_prefer_manual_track_and_preserve_timestamps() -> None:
    runner = Runner(
        {
            "subtitles": {"ru": [{"ext": "vtt"}]},
            "automatic_captions": {"en": [{"ext": "vtt"}]},
        },
        subtitle=(
            b"1\n00:00:00,100 --> 00:00:01,500\nHello\n\n2\n00:00:01,500 --> 00:00:02,000\nWorld\n"
        ),
    )
    provider = YtDlpPlatformContentProvider(
        runner,
        resolver=Resolver(),
        proxy_url="socks5://proxy.example:1080",
    )

    result = asyncio.run(
        provider.find_subtitles(
            "https://example.com/video",
            preferred_languages=("en",),
        )
    )

    assert result is not None
    assert result.source_id == "yt-dlp-manual"
    assert result.chunk.language == "ru"
    assert [segment.text for segment in result.chunk.segments] == ["Hello", "World"]
    assert result.chunk.duration_ms == 2_000
    assert "--write-subs" in runner.calls[1].argv
    assert "--write-auto-subs" not in runner.calls[1].argv
    assert "--convert-subs" in runner.calls[1].argv
    assert "--proxy" in runner.calls[1].argv
    assert runner.calls[1].argv[runner.calls[1].argv.index("--js-runtimes") + 1] == "deno"


def test_platform_subtitles_use_automatic_track_only_when_manual_is_absent() -> None:
    runner = Runner(
        {"subtitles": {}, "automatic_captions": {"en-US": [{"ext": "json3"}]}},
        subtitle=b"1\n00:00:00,000 --> 00:00:01,000\nAutomatic\n",
    )
    provider = YtDlpPlatformContentProvider(runner, resolver=Resolver())

    result = asyncio.run(provider.find_subtitles("https://example.com/video"))

    assert result is not None and result.source_id == "yt-dlp-automatic"
    assert result.chunk.language == "en"
    assert "--write-auto-subs" in runner.calls[1].argv


def test_platform_subtitles_return_none_when_platform_has_no_tracks() -> None:
    runner = Runner({"subtitles": {}, "automatic_captions": {}})
    provider = YtDlpPlatformContentProvider(runner, resolver=Resolver())

    assert asyncio.run(provider.find_subtitles("https://example.com/video")) is None
    assert len(runner.calls) == 1


def test_platform_comments_are_bounded_and_rendered_as_separate_text() -> None:
    runner = Runner(
        {
            "comments": [
                {"author": "Alice", "text": "  Great   video ", "like_count": 7},
                {"author": "Bob", "text": "Thanks", "like_count": 0},
                {"author": "Ignored", "text": "Third"},
            ]
        }
    )
    provider = YtDlpPlatformContentProvider(runner, resolver=Resolver(), max_comments=2)

    result = asyncio.run(provider.fetch_comments("https://example.com/video"))

    text = result.content.decode()
    assert "Alice · 👍 7\nGreat video" in text
    assert "Bob · 👍 0\nThanks" in text
    assert "Ignored" not in text
    assert "youtube:max_comments=2,2,0,0" in runner.calls[0].argv
    assert "--ignore-no-formats-error" in runner.calls[0].argv


def test_platform_content_reports_missing_comments_and_bad_metadata() -> None:
    provider = YtDlpPlatformContentProvider(Runner({}), resolver=Resolver())
    with pytest.raises(NotFoundError):
        asyncio.run(provider.fetch_comments("https://example.com/video"))

    broken = YtDlpPlatformContentProvider(Runner(b"not-json"), resolver=Resolver())
    with pytest.raises(TemporaryUnavailableError):
        asyncio.run(broken.find_subtitles("https://example.com/video"))


def test_platform_comments_propagate_human_verification() -> None:
    class VerificationRunner:
        async def run(self, request):
            return ProcessResult(
                request.argv, 1, b"", b"ERROR: Sign in to confirm you're not a bot"
            )

    provider = YtDlpPlatformContentProvider(VerificationRunner(), resolver=Resolver())

    with pytest.raises(MediaVerificationRequiredError):
        asyncio.run(provider.fetch_comments("https://www.youtube.com/watch?v=example"))


def test_platform_content_uses_youtube_cookies_for_metadata_and_subtitles_only() -> None:
    cookie_file = Path("/private/youtube-cookies.txt")
    runner = Runner(
        {"subtitles": {"ru": [{"ext": "vtt"}]}},
        subtitle=b"1\n00:00:00,000 --> 00:00:01,000\nText\n",
    )
    provider = YtDlpPlatformContentProvider(
        runner, resolver=Resolver(), youtube_cookies_file=cookie_file
    )
    asyncio.run(provider.find_subtitles("https://www.youtube.com/watch?v=abc"))
    assert len(runner.calls) == 2
    for call in runner.calls:
        assert call.argv[call.argv.index("--cookies") + 1] == str(cookie_file)

    other = Runner({"subtitles": {}})
    provider = YtDlpPlatformContentProvider(
        other, resolver=Resolver(), youtube_cookies_file=cookie_file
    )
    asyncio.run(provider.find_subtitles("https://example.com/video"))
    assert "--cookies" not in other.calls[0].argv

    comments = Runner({"comments": [{"author": "A", "text": "Hello"}]})
    provider = YtDlpPlatformContentProvider(
        comments, resolver=Resolver(), youtube_cookies_file=cookie_file
    )
    asyncio.run(provider.fetch_comments("https://m.youtube.com/watch?v=abc"))
    assert "--cookies" in comments.calls[0].argv


def test_subtitle_selection_rejects_invalid_track_maps_and_constructor_limits() -> None:
    assert _select_subtitle({"subtitles": []}, ("ru",)) is None
    with pytest.raises(ValueError):
        YtDlpPlatformContentProvider(Runner({}), max_comments=0)
    with pytest.raises(ValueError):
        YtDlpPlatformContentProvider(Runner({}), javascript_runtime="")
