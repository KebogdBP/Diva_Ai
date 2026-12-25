"""Bounded yt-dlp extraction of platform subtitles and public comments."""

from __future__ import annotations

import json
import tempfile
from datetime import timedelta
from pathlib import Path

from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.errors import NotFoundError, TemporaryUnavailableError, UnsupportedInputError
from diva.infrastructure.intake.http import AddressResolver, SystemAddressResolver
from diva.infrastructure.intelligence.subtitles import _parse_srt
from diva.infrastructure.media.ytdlp import (
    validate_public_media_url,
    youtube_cookie_args,
    ytdlp_failure,
)
from diva.intelligence.contracts import TranscriptChunk
from diva.intelligence.url_content import PlatformComments, PlatformSubtitle


class YtDlpPlatformContentProvider:
    def __init__(
        self,
        runner: ProcessRunner,
        *,
        resolver: AddressResolver | None = None,
        executable: str = "diva-ytdlp",
        proxy_url: str | None = None,
        youtube_cookies_file: Path | None = None,
        max_comments: int = 100,
        max_output_bytes: int = 8 * 1024 * 1024,
        javascript_runtime: str = "deno",
    ) -> None:
        if max_comments <= 0 or max_output_bytes <= 0 or not javascript_runtime.strip():
            raise ValueError("platform content limits must be positive")
        self._runner = runner
        self._resolver = resolver or SystemAddressResolver()
        self._executable = executable
        self._proxy_url = proxy_url
        self._youtube_cookies_file = youtube_cookies_file
        self._max_comments = max_comments
        self._max_output_bytes = max_output_bytes
        self._javascript_runtime = javascript_runtime.strip()

    async def find_subtitles(
        self,
        url: str,
        *,
        preferred_languages: tuple[str, ...] = (),
    ) -> PlatformSubtitle | None:
        await validate_public_media_url(url, self._resolver)
        metadata = await self._metadata(url, comments=False)
        selected = _select_subtitle(metadata, preferred_languages)
        if selected is None:
            return None
        language, automatic = selected
        with tempfile.TemporaryDirectory(prefix="diva-subtitles-") as directory:
            root = Path(directory)
            argv = self._base_argv()
            argv.extend(youtube_cookie_args(url, self._youtube_cookies_file))
            argv.extend(
                (
                    "--skip-download",
                    "--no-playlist",
                    "--write-auto-subs" if automatic else "--write-subs",
                    "--sub-format",
                    "srt/vtt/best",
                    "--convert-subs",
                    "srt",
                    "--sub-langs",
                    language,
                    "--output",
                    str(root / "platform.%(ext)s"),
                    url,
                )
            )
            result = await self._runner.run(
                ProcessRequest(tuple(argv), timedelta(minutes=3), cwd=root)
            )
            if result.returncode != 0:
                raise ytdlp_failure(result.stderr, "platform subtitle download failed")
            outputs = tuple(root.glob("*.srt"))
            if len(outputs) != 1:
                raise TemporaryUnavailableError("platform subtitle output is unavailable")
            content = outputs[0].read_bytes()
        if len(content) > self._max_output_bytes:
            raise UnsupportedInputError("platform subtitles exceed the size limit")
        segments = _parse_srt(content)
        if not segments:
            return None
        chunk = TranscriptChunk(
            0,
            max(segment.end_ms for segment in segments),
            _normalized_language(language),
            segments,
        )
        kind = "automatic" if automatic else "manual"
        return PlatformSubtitle(
            chunk,
            content,
            f"subtitles-{_safe_language(language)}.srt",
            f"yt-dlp-{kind}",
        )

    async def fetch_comments(self, url: str) -> PlatformComments:
        await validate_public_media_url(url, self._resolver)
        metadata = await self._metadata(url, comments=True)
        raw_comments = metadata.get("comments")
        if not isinstance(raw_comments, list) or not raw_comments:
            raise NotFoundError("public comments are unavailable for this link")
        lines: list[str] = []
        for raw in raw_comments[: self._max_comments]:
            if not isinstance(raw, dict):
                continue
            text = " ".join(str(raw.get("text", "")).split())[:4_000]
            if not text:
                continue
            author = " ".join(str(raw.get("author", "Зритель")).split())[:200] or "Зритель"
            likes = raw.get("like_count")
            suffix = (
                f" · 👍 {likes}" if isinstance(likes, int) and not isinstance(likes, bool) else ""
            )
            lines.append(f"{author}{suffix}\n{text}")
        if not lines:
            raise NotFoundError("public comments are unavailable for this link")
        content = ("\n\n---\n\n".join(lines) + "\n").encode("utf-8")
        if len(content) > self._max_output_bytes:
            raise UnsupportedInputError("platform comments exceed the size limit")
        return PlatformComments(content)

    async def _metadata(self, url: str, *, comments: bool) -> dict[str, object]:
        argv = self._base_argv()
        argv.extend(youtube_cookie_args(url, self._youtube_cookies_file))
        argv.extend(("--skip-download", "--no-playlist", "--dump-single-json"))
        if comments:
            argv.extend(
                (
                    "--write-comments",
                    # Public comment threads can still be available when YouTube refuses
                    # to expose playable formats to a datacenter IP.  Comment extraction
                    # only needs the watch page and continuation API, so do not abort the
                    # metadata request solely because the player returned an anti-bot
                    # response with no formats.
                    "--ignore-no-formats-error",
                    "--extractor-args",
                    f"youtube:max_comments={self._max_comments},{self._max_comments},0,0",
                )
            )
        else:
            argv.append("--no-write-comments")
        argv.append(url)
        result = await self._runner.run(
            ProcessRequest(
                tuple(argv),
                timedelta(minutes=5 if comments else 2),
                stdout_limit_bytes=self._max_output_bytes,
            )
        )
        if result.returncode != 0:
            raise ytdlp_failure(result.stderr, "platform metadata extraction failed")
        try:
            metadata = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise TemporaryUnavailableError("platform returned invalid metadata") from error
        if not isinstance(metadata, dict):
            raise TemporaryUnavailableError("platform returned invalid metadata")
        return metadata

    def _base_argv(self) -> list[str]:
        argv = [
            self._executable,
            "--no-config",
            "--no-update",
            "--no-warnings",
            "--js-runtimes",
            self._javascript_runtime,
        ]
        if self._proxy_url is not None:
            argv.extend(("--proxy", self._proxy_url))
        return argv


def _select_subtitle(
    metadata: dict[str, object],
    preferred_languages: tuple[str, ...],
) -> tuple[str, bool] | None:
    manual = _track_languages(metadata.get("subtitles"))
    automatic = _track_languages(metadata.get("automatic_captions"))
    wanted = tuple(language.strip().lower() for language in preferred_languages if language.strip())
    for tracks, is_automatic in ((manual, False), (automatic, True)):
        for preferred in wanted:
            match = next(
                (
                    language
                    for language in tracks
                    if language.lower() == preferred or language.lower().startswith(f"{preferred}-")
                ),
                None,
            )
            if match is not None:
                return match, is_automatic
        if tracks:
            return tracks[0], is_automatic
    return None


def _track_languages(value: object) -> tuple[str, ...]:
    if not isinstance(value, dict):
        return ()
    return tuple(key for key, tracks in value.items() if isinstance(key, str) and tracks)


def _normalized_language(language: str) -> str:
    normalized = language.partition("-")[0].strip().lower()
    return normalized if 2 <= len(normalized) <= 3 and normalized.isalpha() else "und"


def _safe_language(language: str) -> str:
    return (
        "".join(character for character in language if character.isalnum() or character in "-_")[
            :32
        ]
        or "und"
    )
