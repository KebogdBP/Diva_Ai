"""yt-dlp content source with bounded playlists and guarded initial DNS."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import tempfile
import unicodedata
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp

from diva.application.ports.files import IncomingContent
from diva.application.ports.media import DownloadJob, ProgressCallback
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.errors import (
    DivaError,
    LimitExceededError,
    MediaRegionRestrictedError,
    MediaUnavailableError,
    MediaVerificationRequiredError,
    TemporaryUnavailableError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.media import MediaKind, MediaProgress, ProgressUnit, TimeRange
from diva.infrastructure.intake.http import (
    AddressResolver,
    GuardedAiohttpResolver,
    SystemAddressResolver,
)

_MIME_TYPES = {
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "video/webm",
    ".zip": "application/zip",
}
_AUDIO_SUFFIXES = (".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav")
_ALLOWED_PUBLIC_PORTS = frozenset({80, 443})
_TIKTOK_PROXY_ERROR = b"status code 10231"


def _retry_tiktok_without_proxy(url: str, stderr: bytes, proxy_url: str | None) -> bool:
    host = urlsplit(url).hostname or ""
    return (
        proxy_url is not None
        and (host == "tiktok.com" or host.endswith(".tiktok.com"))
        and _TIKTOK_PROXY_ERROR in stderr.lower()
    )


def _remove_proxy(argv: list[str]) -> tuple[str, ...]:
    direct = list(argv)
    index = direct.index("--proxy")
    del direct[index : index + 2]
    return tuple(direct)


@dataclass(frozen=True, slots=True)
class EmbeddedAudio:
    url: str
    title: str | None = None


@dataclass(frozen=True, slots=True)
class PlaylistMetadata:
    title: str
    item_titles: tuple[str, ...]

    @property
    def item_count(self) -> int:
        return len(self.item_titles)


type EmbeddedAudioResolver = Callable[[str], Awaitable[EmbeddedAudio | str | None]]


def youtube_cookie_args(url: str, cookie_file: Path | None) -> tuple[str, ...]:
    """Use account cookies only for YouTube hosts, never for arbitrary input URLs."""
    if cookie_file is None:
        return ()
    host = urlsplit(url).hostname or ""
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        return ("--cookies", str(cookie_file))
    return ()


class YtDlpAdapter:
    def __init__(
        self,
        runner: ProcessRunner,
        *,
        resolver: AddressResolver | None = None,
        executable: str = "diva-ytdlp",
        max_playlist_items: int = 10,
        chunk_size: int = 64 * 1024,
        proxy_url: str | None = None,
        youtube_cookies_file: Path | None = None,
        concurrent_fragments: int = 4,
        ffmpeg_executable: str = "ffmpeg",
        ffprobe_executable: str = "ffprobe",
        javascript_runtime: str = "deno",
        external_downloader: str | None = None,
        embedded_audio_resolver: EmbeddedAudioResolver | None = None,
        allowed_private_hosts: frozenset[str] = frozenset(),
    ) -> None:
        if (
            max_playlist_items <= 0
            or chunk_size <= 0
            or concurrent_fragments <= 0
            or not javascript_runtime.strip()
            or (external_downloader is not None and not external_downloader.strip())
        ):
            raise ValidationError("yt-dlp limits must be positive")
        self._runner = runner
        self._resolver = resolver or SystemAddressResolver()
        self._executable = executable
        self._max_playlist_items = max_playlist_items
        self._chunk_size = chunk_size
        self._proxy_url = proxy_url
        self._youtube_cookies_file = youtube_cookies_file
        self._concurrent_fragments = concurrent_fragments
        self._ffmpeg_executable = ffmpeg_executable
        self._ffprobe_executable = ffprobe_executable
        self._javascript_runtime = javascript_runtime.strip()
        self._external_downloader = (
            external_downloader.strip() if external_downloader is not None else None
        )
        self._embedded_audio_resolver = embedded_audio_resolver
        self._allowed_private_hosts = allowed_private_hosts

    def download(
        self,
        job: DownloadJob,
        *,
        progress: ProgressCallback | None = None,
    ) -> _YtDlpContentSource:
        if job.max_items > self._max_playlist_items:
            raise LimitExceededError("requested playlist exceeds configured limit")
        return _YtDlpContentSource(
            self._runner,
            self._resolver,
            self._executable,
            job,
            self._chunk_size,
            progress,
            self._proxy_url,
            self._youtube_cookies_file,
            self._concurrent_fragments,
            self._ffmpeg_executable,
            self._ffprobe_executable,
            self._javascript_runtime,
            self._external_downloader,
            self._embedded_audio_resolver,
            self._allowed_private_hosts,
        )


class _YtDlpContentSource:
    def __init__(
        self,
        runner: ProcessRunner,
        resolver: AddressResolver,
        executable: str,
        job: DownloadJob,
        chunk_size: int,
        progress: ProgressCallback | None,
        proxy_url: str | None,
        youtube_cookies_file: Path | None,
        concurrent_fragments: int,
        ffmpeg_executable: str,
        ffprobe_executable: str,
        javascript_runtime: str,
        external_downloader: str | None,
        embedded_audio_resolver: EmbeddedAudioResolver | None,
        allowed_private_hosts: frozenset[str],
    ) -> None:
        self._runner = runner
        self._resolver = resolver
        self._executable = executable
        self._job = job
        self._chunk_size = chunk_size
        self._progress = progress
        self._proxy_url = proxy_url
        self._youtube_cookies_file = youtube_cookies_file
        self._concurrent_fragments = concurrent_fragments
        self._ffmpeg_executable = ffmpeg_executable
        self._ffprobe_executable = ffprobe_executable
        self._javascript_runtime = javascript_runtime
        self._external_downloader = external_downloader
        self._embedded_audio_resolver = embedded_audio_resolver or self._resolve_embedded_audio
        self._allowed_private_hosts = allowed_private_hosts

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        await validate_public_media_url(
            self._job.url,
            self._resolver,
            allowed_private_hosts=self._allowed_private_hosts,
        )
        with tempfile.TemporaryDirectory(prefix="diva-download-") as directory:
            root = Path(directory)
            playlist = (
                await self._playlist_metadata(self._job.url) if self._job.max_items > 1 else None
            )
            title_template = (
                "%(track,title,fulltitle,id|media)"
                if self._job.kind is MediaKind.AUDIO
                else "%(title,fulltitle,id|media)"
            )
            template = (
                root / (f"%(playlist_index)03d - {title_template}.160B [%(id|source).40B].%(ext)s")
                if playlist is not None
                else root / f"{title_template}.180B [%(id|source).40B].%(ext)s"
            )
            embedded_title: str | None = None
            argv = self._download_argv(template, self._job.url)
            result = await self._runner.run(
                ProcessRequest(
                    tuple(argv),
                    self._job.timeout,
                    cwd=root,
                    stdout_line_handler=self._handle_progress,
                )
            )
            if result.returncode != 0 and _retry_tiktok_without_proxy(
                self._job.url, result.stderr, self._proxy_url
            ):
                _discard_partial_outputs(root)
                result = await self._runner.run(
                    ProcessRequest(
                        _remove_proxy(argv),
                        self._job.timeout,
                        cwd=root,
                        stdout_line_handler=self._handle_progress,
                    )
                )
            failure = (
                ytdlp_failure(result.stderr, "yt-dlp download failed")
                if result.returncode != 0
                else None
            )
            if isinstance(failure, MediaVerificationRequiredError):
                raise failure
            if failure is not None and self._job.kind is MediaKind.AUDIO and playlist is None:
                embedded_audio = await self._embedded_audio_resolver(self._job.url)
                if embedded_audio is not None:
                    if isinstance(embedded_audio, str):
                        embedded_url = embedded_audio
                    else:
                        embedded_url = embedded_audio.url
                        embedded_title = embedded_audio.title
                    await validate_public_media_url(
                        embedded_url,
                        self._resolver,
                        allowed_private_hosts=self._allowed_private_hosts,
                    )
                    _discard_partial_outputs(root)
                    argv = self._download_argv(
                        template,
                        embedded_url,
                        referer=self._job.url,
                    )
                    result = await self._runner.run(
                        ProcessRequest(
                            tuple(argv),
                            self._job.timeout,
                            cwd=root,
                            stdout_line_handler=self._handle_progress,
                        )
                    )
                    failure = (
                        ytdlp_failure(result.stderr, "yt-dlp download failed")
                        if result.returncode != 0
                        else None
                    )
            if failure is not None:
                raise failure
            outputs = tuple(
                path
                for path in sorted(root.rglob("*"))
                if path.is_file()
                and not path.is_symlink()
                and not path.name.endswith((".part", ".ytdl"))
            )
            if playlist is not None:
                output = await self._archive_playlist(root, outputs, playlist)
            elif len(outputs) != 1:
                raise LimitExceededError("download must produce exactly one media file")
            else:
                output = outputs[0]
            if embedded_title is not None:
                output = _rename_with_title(output, embedded_title)
            if self._job.time_range is not None:
                output = await self._trim_media(output, self._job.time_range, root)
            size = output.stat().st_size
            if size <= 0:
                raise TemporaryUnavailableError("yt-dlp produced an empty output")
            if size > self._job.max_bytes:
                raise LimitExceededError("download exceeded its byte limit")
            mime_type = _MIME_TYPES.get(output.suffix.lower(), "application/octet-stream")
            yield IncomingContent(
                output.name,
                mime_type,
                size,
                _file_chunks(output, self._chunk_size),
            )

    def _download_argv(
        self,
        template: Path,
        url: str,
        *,
        referer: str | None = None,
    ) -> list[str]:
        argv = [
            self._executable,
            "--no-config",
            "--no-update",
            "--no-warnings",
            "--newline",
            "--progress-template",
            (
                "download:download:%(progress.downloaded_bytes)s/"
                "%(progress.total_bytes,progress.total_bytes_estimate)s"
            ),
            "--playlist-end",
            str(self._job.max_items),
            "--retries",
            "5",
            "--fragment-retries",
            "5",
            "--concurrent-fragments",
            str(self._concurrent_fragments),
            "--js-runtimes",
            self._javascript_runtime,
            "--max-filesize",
            str(self._job.max_bytes),
            "--windows-filenames",
            "--output",
            str(template),
        ]
        if self._job.max_items == 1:
            argv.append("--no-playlist")
        else:
            argv.append("--yes-playlist")
        if self._proxy_url is not None:
            argv.extend(("--proxy", self._proxy_url))
        argv.extend(youtube_cookie_args(url, self._youtube_cookies_file))
        if self._external_downloader is not None:
            argv.extend(("--external-downloader", self._external_downloader))
        if referer is not None:
            argv.extend(("--referer", referer))
        if self._job.kind is MediaKind.AUDIO:
            bitrate = self._job.audio_bitrate_kbps or 192
            argv.extend(
                (
                    "--extract-audio",
                    "--audio-format",
                    "mp3",
                    "--audio-quality",
                    f"{bitrate}K",
                    "--embed-metadata",
                )
            )
        else:
            argv.extend(
                (
                    "--format",
                    _video_format(self._job.video_height),
                    "--merge-output-format",
                    "mp4",
                )
            )
        argv.append(url)
        return argv

    async def _playlist_metadata(self, url: str) -> PlaylistMetadata:
        argv = [
            self._executable,
            "--no-config",
            "--no-update",
            "--no-warnings",
            "--flat-playlist",
            "--playlist-end",
            str(self._job.max_items + 1),
            "--dump-single-json",
            "--yes-playlist",
            "--js-runtimes",
            self._javascript_runtime,
        ]
        if self._proxy_url is not None:
            argv.extend(("--proxy", self._proxy_url))
        argv.extend(youtube_cookie_args(url, self._youtube_cookies_file))
        argv.append(url)
        result = await self._runner.run(ProcessRequest(tuple(argv), self._job.timeout))
        if result.returncode != 0 and _retry_tiktok_without_proxy(
            url, result.stderr, self._proxy_url
        ):
            result = await self._runner.run(ProcessRequest(_remove_proxy(argv), self._job.timeout))
        if result.returncode != 0:
            raise ytdlp_failure(result.stderr, "yt-dlp playlist lookup failed")
        try:
            payload = json.loads(result.stdout)
            entries = payload["entries"]
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise UnsupportedInputError("URL does not contain a readable playlist") from error
        if not isinstance(entries, list) or not entries:
            raise UnsupportedInputError("URL does not contain a readable playlist")
        if len(entries) > self._job.max_items:
            raise LimitExceededError(
                f"playlist contains more than {self._job.max_items} supported tracks"
            )
        raw_title = payload.get("title")
        title = _clean_title(raw_title) if isinstance(raw_title, str) else None
        item_titles = tuple(
            _playlist_item_title(entry, index) for index, entry in enumerate(entries, 1)
        )
        return PlaylistMetadata(title or "playlist", item_titles)

    async def _archive_playlist(
        self,
        root: Path,
        outputs: tuple[Path, ...],
        playlist: PlaylistMetadata,
    ) -> Path:
        if len(outputs) != playlist.item_count or any(path.stat().st_size <= 0 for path in outputs):
            raise TemporaryUnavailableError("yt-dlp produced an incomplete playlist")
        if sum(path.stat().st_size for path in outputs) > self._job.max_bytes:
            raise LimitExceededError("downloaded playlist exceeded its byte limit")
        archive_path = root / _playlist_archive_name(playlist.title)

        def build() -> None:
            with zipfile.ZipFile(
                archive_path,
                "w",
                compression=zipfile.ZIP_STORED,
                strict_timestamps=False,
            ) as archive:
                for index, (path, title) in enumerate(
                    zip(outputs, playlist.item_titles, strict=True),
                    1,
                ):
                    archive.write(
                        path,
                        arcname=f"{index:03d} - {_bounded_title(title, 150)}{path.suffix.lower()}",
                    )

        await asyncio.to_thread(build)
        return archive_path

    async def _resolve_embedded_audio(self, page_url: str) -> EmbeddedAudio | None:
        guarded_resolver = GuardedAiohttpResolver(
            self._resolver,
            self._allowed_private_hosts,
        )
        connector = aiohttp.TCPConnector(resolver=guarded_resolver, use_dns_cache=False)
        timeout = aiohttp.ClientTimeout(total=min(self._job.timeout.total_seconds(), 30))
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout, connector=connector) as session,
                session.get(
                    page_url,
                    headers={"User-Agent": "Diva_Ai/1.0"},
                    max_redirects=3,
                ) as response,
            ):
                if response.status >= 500:
                    raise TemporaryUnavailableError("audio page is temporarily unavailable")
                if response.status != 200:
                    return None
                content = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    content.extend(chunk)
                    if len(content) > 2 * 1024 * 1024:
                        raise LimitExceededError("audio page exceeds HTML scan limit")
        except (TimeoutError, aiohttp.ClientError) as error:
            raise TemporaryUnavailableError("audio page lookup failed") from error
        parser = _EmbeddedAudioParser(page_url)
        parser.feed(content.decode(response.charset or "utf-8", errors="replace"))
        for candidate in parser.candidates:
            await validate_public_media_url(
                candidate,
                self._resolver,
                allowed_private_hosts=self._allowed_private_hosts,
            )
            return EmbeddedAudio(candidate, parser.title)
        return None

    async def _trim_media(self, source: Path, time_range: TimeRange, root: Path) -> Path:
        duration_ms = await self._probe_duration_ms(source)
        if time_range.end_ms > duration_ms:
            raise ValidationError("requested media segment exceeds input duration")
        is_audio = self._job.kind is MediaKind.AUDIO
        output = root / f"{source.stem}-trimmed.{('mp3' if is_audio else 'mp4')}"
        output_arguments = (
            (
                "-map",
                "0:a:0",
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                f"{self._job.audio_bitrate_kbps or 192}k",
            )
            if is_audio
            else (
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
            )
        )
        result = await self._runner.run(
            ProcessRequest(
                (
                    self._ffmpeg_executable,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-ss",
                    _timestamp(time_range.start_ms),
                    "-i",
                    str(source),
                    "-t",
                    _timestamp(time_range.duration_ms),
                    *output_arguments,
                    str(output),
                ),
                self._job.timeout,
                cwd=root,
            )
        )
        if result.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
            raise UnsupportedInputError("FFmpeg could not trim downloaded media")
        source.unlink(missing_ok=True)
        return output

    async def _probe_duration_ms(self, source: Path) -> int:
        result = await self._runner.run(
            ProcessRequest(
                (
                    self._ffprobe_executable,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(source),
                ),
                self._job.timeout,
            )
        )
        if result.returncode != 0:
            raise UnsupportedInputError("FFprobe could not inspect downloaded media")
        try:
            payload = json.loads(result.stdout)
            duration_ms = round(float(payload["format"]["duration"]) * 1000)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise UnsupportedInputError("FFprobe returned invalid media duration") from error
        if duration_ms <= 0:
            raise UnsupportedInputError("downloaded media duration is unavailable")
        return duration_ms

    async def _handle_progress(self, line: bytes) -> None:
        if self._progress is None or not line.startswith(b"download:"):
            return
        downloaded, separator, total = line.removeprefix(b"download:").partition(b"/")
        if not separator:
            return
        try:
            completed_bytes = int(downloaded)
            total_bytes = int(total)
        except ValueError:
            return
        if total_bytes <= 0:
            return
        await self._progress(MediaProgress(completed_bytes, total_bytes, ProgressUnit.BYTES))


class _EmbeddedAudioParser(HTMLParser):
    def __init__(self, page_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._page_url = page_url
        self.candidates: list[str] = []
        self._in_title = False
        self._document_title: list[str] = []
        self._social_title: str | None = None

    @property
    def title(self) -> str | None:
        return self._social_title or _clean_title("".join(self._document_title))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs if value}
        if tag == "title":
            self._in_title = True
        if (
            tag == "meta"
            and values.get("property", values.get("name", "")).lower()
            in {"og:title", "twitter:title"}
            and (value := values.get("content"))
        ):
            self._social_title = _clean_title(value)
        raw_candidates: list[str] = []
        for name in ("data-audio-file", "data-mp3"):
            if value := values.get(name):
                raw_candidates.append(value)
        if tag in {"audio", "source"} and (value := values.get("src")):
            raw_candidates.append(value)
        if (
            tag == "meta"
            and values.get("property", "").lower()
            in {"og:audio", "og:audio:url", "og:audio:secure_url"}
            and (value := values.get("content"))
        ):
            raw_candidates.append(value)
        for raw_candidate in raw_candidates:
            candidate = urljoin(self._page_url, raw_candidate.strip())
            parsed = urlsplit(candidate)
            if (
                parsed.scheme in {"http", "https"}
                and parsed.hostname is not None
                and parsed.username is None
                and parsed.password is None
                and parsed.path.lower().endswith(_AUDIO_SUFFIXES)
                and candidate not in self.candidates
            ):
                self.candidates.append(candidate)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._document_title.append(data)


def _clean_title(value: str) -> str | None:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]+", " ", normalized)
    normalized = " ".join(normalized.split()).strip(" .")
    return normalized or None


def _playlist_item_title(entry: object, index: int) -> str:
    if not isinstance(entry, dict):
        return f"Дорожка {index}"
    candidates: list[str] = []
    for key in ("track", "alt_title", "title", "fulltitle"):
        value = entry.get(key)
        if isinstance(value, str) and (cleaned := _clean_title(value)) is not None:
            candidates.append(cleaned)
    for key in ("url", "webpage_url", "original_url"):
        value = entry.get(key)
        if isinstance(value, str) and (filename_title := _url_filename_title(value)) is not None:
            candidates.append(filename_title)
    for candidate in candidates:
        if not _is_generic_track_title(candidate):
            return candidate
    if candidates:
        return candidates[0]
    raw_id = entry.get("id")
    if isinstance(raw_id, str) and (cleaned_id := _clean_title(raw_id)) is not None:
        return cleaned_id
    return f"Дорожка {index}"


def _url_filename_title(value: str) -> str | None:
    filename = Path(unquote(urlsplit(value).path)).name
    if not filename:
        return None
    return _clean_title(Path(filename).stem)


def _is_generic_track_title(value: str) -> bool:
    return (
        re.fullmatch(
            r"(?:audio|song|track|аудио|дорожка)\s*[-_#№.]?\s*0*\d+",
            value,
            flags=re.IGNORECASE,
        )
        is not None
    )


def _bounded_title(value: str, byte_limit: int) -> str:
    encoded = value.encode("utf-8")[:byte_limit]
    return encoded.decode("utf-8", errors="ignore").rstrip(" .") or "Дорожка"


def _rename_with_title(source: Path, title: str) -> Path:
    cleaned = _clean_title(title)
    if cleaned is None:
        return source
    encoded = cleaned.encode("utf-8")
    if len(encoded) > 180:
        encoded = encoded[:180]
        cleaned = encoded.decode("utf-8", errors="ignore").rstrip(" .")
    if not cleaned:
        return source
    destination = source.with_name(f"{cleaned}{source.suffix.lower()}")
    source.replace(destination)
    return destination


def _playlist_archive_name(title: str) -> str:
    suffix = " - playlist.zip"
    encoded_limit = 180 - len(suffix.encode("utf-8"))
    encoded = title.encode("utf-8")[:encoded_limit]
    safe_title = encoded.decode("utf-8", errors="ignore").rstrip(" .") or "playlist"
    return f"{safe_title}{suffix}"


def ytdlp_failure(stderr: bytes, temporary_detail: str) -> DivaError:
    """Classify an extractor error without exposing raw output to users or logs."""
    message = stderr.decode("utf-8", errors="replace").casefold().replace("\u2019", "'")
    verification_markers = (
        "confirm you're not a bot",
        "confirm you're not a robot",
        "verify that you are human",
    )
    if any(marker in message for marker in verification_markers):
        return MediaVerificationRequiredError()
    region_markers = (
        "not available in your country",
        "geo-restricted",
    )
    if any(marker in message for marker in region_markers):
        return MediaRegionRestrictedError("source is unavailable in the current region")
    permanent_markers = (
        "video unavailable",
        "private video",
        "members-only content",
        "blocked due to the claimed content",
        "blocked by the copyright owner",
        "has been removed",
        "account associated with this video has been terminated",
    )
    if any(marker in message for marker in permanent_markers):
        return MediaUnavailableError("source reports that media is unavailable")
    return TemporaryUnavailableError(temporary_detail)


def _discard_partial_outputs(root: Path) -> None:
    for path in root.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)


async def validate_public_media_url(
    url: str,
    resolver: AddressResolver,
    *,
    allowed_private_hosts: frozenset[str] = frozenset(),
) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ValidationError("only absolute HTTP(S) download URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("download URL credentials are not allowed")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValidationError("download URL port is invalid") from error
    if port not in _ALLOWED_PUBLIC_PORTS and parsed.hostname not in allowed_private_hosts:
        raise ValidationError("download URL uses a disallowed public port")
    addresses = await resolver.resolve(parsed.hostname, port)
    if not addresses or (
        parsed.hostname not in allowed_private_hosts
        and any(not ipaddress.ip_address(address).is_global for address in addresses)
    ):
        raise ValidationError("download URL resolves to a non-public address")


def _video_format(height: int | None) -> str:
    if height is None:
        return (
            "bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo+bestaudio/best[ext=mp4]/best"
        )
    return (
        f"bestvideo[ext=mp4][vcodec^=avc1][height<={height}]+bestaudio[ext=m4a]/"
        f"bestvideo[ext=mp4][height<={height}]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={height}]+bestaudio/"
        f"best[ext=mp4][height<={height}]/best[height<={height}]/"
        "best[ext=mp4]/best"
    )


def _timestamp(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"


async def _file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)
