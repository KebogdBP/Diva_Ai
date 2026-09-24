"""Embedded subtitle extraction through managed FFprobe and FFmpeg processes."""

from __future__ import annotations

import html
import json
import re
from datetime import timedelta

from diva.application.ports.files import ArtifactStore
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.artifacts import Artifact
from diva.core.errors import UnsupportedInputError
from diva.intelligence.contracts import RawTranscriptSegment, TranscriptChunk

_BLOCK_SPLIT = re.compile(r"\r?\n\s*\r?\n")
_TIMELINE = re.compile(
    r"(?P<start>\d{2,}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+"
    r"(?P<end>\d{2,}:\d{2}:\d{2}[,.]\d{3})"
)
_TAG = re.compile(r"<[^>]*>")


class FFmpegSubtitleSource:
    source_id = "ffmpeg-embedded"

    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        *,
        ffprobe_executable: str = "ffprobe",
        ffmpeg_executable: str = "ffmpeg",
        max_output_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        if max_output_bytes <= 0:
            raise ValueError("subtitle output limit must be positive")
        self._store = store
        self._runner = runner
        self._ffprobe_executable = ffprobe_executable
        self._ffmpeg_executable = ffmpeg_executable
        self._max_output_bytes = max_output_bytes

    async def find(
        self,
        artifact: Artifact,
        *,
        preferred_languages: tuple[str, ...],
    ) -> TranscriptChunk | None:
        async with self._store.local_path(artifact) as path:
            probe = await self._runner.run(
                ProcessRequest(
                    (
                        self._ffprobe_executable,
                        "-v",
                        "error",
                        "-select_streams",
                        "s",
                        "-show_entries",
                        "stream=index:stream_tags=language",
                        "-of",
                        "json",
                        str(path),
                    ),
                    timeout=timedelta(seconds=30),
                )
            )
            if probe.returncode != 0:
                raise UnsupportedInputError("FFprobe could not inspect embedded subtitles")
            stream = _select_stream(probe.stdout, preferred_languages)
            if stream is None:
                return None
            index, language = stream
            extracted = await self._runner.run(
                ProcessRequest(
                    (
                        self._ffmpeg_executable,
                        "-nostdin",
                        "-hide_banner",
                        "-v",
                        "error",
                        "-i",
                        str(path),
                        "-map",
                        f"0:{index}",
                        "-f",
                        "srt",
                        "pipe:1",
                    ),
                    timeout=timedelta(minutes=2),
                    stdout_limit_bytes=self._max_output_bytes,
                )
            )
        if extracted.returncode != 0:
            return None
        segments = _parse_srt(extracted.stdout)
        if not segments:
            return None
        return TranscriptChunk(
            0,
            max(segment.end_ms for segment in segments),
            language,
            segments,
        )


def _select_stream(
    payload: bytes,
    preferred_languages: tuple[str, ...],
) -> tuple[int, str] | None:
    try:
        root = json.loads(payload)
        raw_streams = root["streams"]
        if not isinstance(raw_streams, list):
            raise TypeError
        streams = [_stream(value) for value in raw_streams]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise UnsupportedInputError("FFprobe returned invalid subtitle metadata") from error
    if not streams:
        return None
    wanted = tuple(language.strip().lower() for language in preferred_languages if language.strip())
    for preferred in wanted:
        for index, language in streams:
            if language == preferred or language.startswith(f"{preferred}-"):
                return index, preferred
    index, language = streams[0]
    return index, language or "und"


def _stream(value: object) -> tuple[int, str]:
    if not isinstance(value, dict):
        raise TypeError
    index = value["index"]
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        raise TypeError
    tags = value.get("tags", {})
    if not isinstance(tags, dict):
        raise TypeError
    raw_language = tags.get("language", "")
    language = str(raw_language).strip().lower()
    return index, language


def _parse_srt(payload: bytes) -> tuple[RawTranscriptSegment, ...]:
    text = payload.decode("utf-8", errors="replace").lstrip("\ufeff")
    parsed: list[RawTranscriptSegment] = []
    for block in _BLOCK_SPLIT.split(text.strip()):
        lines = block.splitlines()
        timeline_index = next(
            (index for index, line in enumerate(lines) if _TIMELINE.fullmatch(line.strip())),
            None,
        )
        if timeline_index is None:
            continue
        match = _TIMELINE.fullmatch(lines[timeline_index].strip())
        if match is None:
            continue
        content = " ".join(line.strip() for line in lines[timeline_index + 1 :]).strip()
        content = html.unescape(_TAG.sub("", content)).strip()
        if not content:
            continue
        start_ms = _timecode(match.group("start"))
        end_ms = _timecode(match.group("end"))
        if end_ms <= start_ms:
            continue
        parsed.append(RawTranscriptSegment(start_ms, end_ms, content))
    return tuple(parsed)


def _timecode(value: str) -> int:
    hours, minutes, seconds_milliseconds = value.replace(",", ".").split(":")
    seconds, milliseconds = seconds_milliseconds.split(".")
    return int(hours) * 3_600_000 + int(minutes) * 60_000 + int(seconds) * 1_000 + int(milliseconds)
