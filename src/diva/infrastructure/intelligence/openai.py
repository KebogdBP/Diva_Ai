"""OpenAI file-transcription adapter with bounded multipart responses."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import aiohttp

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
    UnsupportedInputError,
    ValidationError,
)
from diva.intelligence.contracts import (
    PreparedAudio,
    RawTranscriptSegment,
    TranscriptChunk,
    TranscriptionRequest,
)

type SessionFactory = Callable[[], AbstractAsyncContextManager[aiohttp.ClientSession]]

_LANGUAGE_NAMES = {
    "english": "en",
    "russian": "ru",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "portuguese": "pt",
    "ukrainian": "uk",
    "chinese": "zh",
    "japanese": "ja",
    "korean": "ko",
}


class OpenAITranscriptionProvider:
    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str = "https://api.openai.com/v1/audio/transcriptions",
        timeout_seconds: int = 20 * 60,
        max_response_bytes: int = 10 * 1024 * 1024,
        cost_microunits_per_minute: int = 6_000,
        proxy_url: str | None = None,
        session_factory: SessionFactory | None = None,
        provider_id: str = "openai",
        supported_models: frozenset[str] = frozenset({"whisper-1"}),
    ) -> None:
        if not api_key.strip():
            raise ValueError("OpenAI API key must not be empty")
        if timeout_seconds <= 0 or max_response_bytes <= 0:
            raise ValueError("OpenAI transcription limits must be positive")
        if cost_microunits_per_minute < 0:
            raise ValueError("OpenAI transcription cost must not be negative")
        if not provider_id.strip() or not supported_models:
            raise ValueError("transcription provider ID and models must not be empty")
        self._api_key = api_key.strip()
        self._endpoint = endpoint
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._cost_microunits_per_minute = cost_microunits_per_minute
        self._proxy_url = proxy_url
        self._session_factory = session_factory or self._new_session
        self._provider_id = provider_id.strip()
        self._supported_models = supported_models

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def __repr__(self) -> str:
        return (
            "OpenAITranscriptionProvider("
            f"provider_id={self._provider_id!r}, endpoint={self._endpoint!r}, "
            "api_key=<configured>)"
        )

    def _new_session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(timeout=self._timeout)

    async def transcribe(
        self,
        audio: tuple[PreparedAudio, ...],
        request: TranscriptionRequest,
    ) -> tuple[TranscriptChunk, ...]:
        if request.model not in self._supported_models:
            raise UnsupportedInputError("configured transcription model is not supported")
        if request.diarization:
            raise UnsupportedInputError("configured transcription model has no speaker diarization")
        if not audio:
            raise ValidationError("prepared audio must contain at least one chunk")
        chunks: list[TranscriptChunk] = []
        async with self._session_factory() as session:
            for prepared in audio:
                prepared.content.seek(0)
                form = aiohttp.FormData()
                form.add_field(
                    "file",
                    prepared.content,
                    filename=prepared.filename,
                    content_type=prepared.mime_type,
                )
                form.add_field("model", request.model)
                form.add_field("response_format", "verbose_json")
                form.add_field("timestamp_granularities[]", "segment")
                if request.language is not None:
                    form.add_field("language", request.language)
                try:
                    async with session.post(
                        self._endpoint,
                        data=form,
                        headers={"Authorization": f"Bearer {self._api_key}"},
                        proxy=self._proxy_url,
                    ) as response:
                        payload = await _bounded_response(response, self._max_response_bytes)
                        if response.status == 429 or response.status >= 500:
                            raise ExternalServiceUnavailableError(
                                f"{self._provider_id} transcription is temporarily unavailable"
                            )
                        if response.status >= 400:
                            raise ValidationError(
                                f"{self._provider_id} rejected the transcription request"
                            )
                except (TimeoutError, aiohttp.ClientError) as error:
                    raise ExternalServiceUnavailableError(
                        f"{self._provider_id} transcription request failed"
                    ) from error
                chunks.append(
                    _parse_transcription(
                        payload,
                        prepared,
                        request,
                        self._cost_microunits_per_minute,
                        self._provider_id,
                    )
                )
        return tuple(chunks)


async def _bounded_response(response: aiohttp.ClientResponse, limit: int) -> bytes:
    declared = response.content_length
    if declared is not None and declared > limit:
        raise LimitExceededError("transcription provider response is too large")
    content = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        content.extend(chunk)
        if len(content) > limit:
            raise LimitExceededError("transcription provider response is too large")
    return bytes(content)


def _parse_transcription(
    payload: bytes,
    prepared: PreparedAudio,
    request: TranscriptionRequest,
    cost_per_minute: int,
    provider_id: str,
) -> TranscriptChunk:
    try:
        root = json.loads(payload)
        raw_segments = root["segments"]
        if not isinstance(raw_segments, list):
            raise TypeError
        segments = tuple(_segment(value) for value in raw_segments)
        if not segments:
            raise ValueError
        raw_language = str(root.get("language", "und")).strip().lower()
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ExternalServiceUnavailableError(
            f"{provider_id} returned an invalid transcription response"
        ) from error
    duration_ms = max(prepared.duration_ms, max(segment.end_ms for segment in segments))
    language = request.language or _LANGUAGE_NAMES.get(raw_language, raw_language)
    if not _language_tag(language):
        language = "und"
    cost = math.ceil(prepared.duration_ms * cost_per_minute / 60_000)
    return TranscriptChunk(
        prepared.offset_ms,
        duration_ms,
        language,
        segments,
        prepared.duration_ms,
        cost,
    )


def _segment(value: object) -> RawTranscriptSegment:
    if not isinstance(value, dict):
        raise TypeError
    start_ms = _milliseconds(value["start"])
    end_ms = _milliseconds(value["end"])
    text = str(value["text"]).strip()
    if end_ms <= start_ms or not text:
        raise ValueError
    return RawTranscriptSegment(start_ms, end_ms, text)


def _milliseconds(value: Any) -> int:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise TypeError
    return round(float(value) * 1_000)


def _language_tag(value: str) -> bool:
    parts = value.split("-")
    return bool(parts and 2 <= len(parts[0]) <= 3 and parts[0].isalpha())
