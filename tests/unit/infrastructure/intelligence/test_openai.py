from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from aiohttp import web

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
    UnsupportedInputError,
    ValidationError,
)
from diva.infrastructure.intelligence.openai import OpenAITranscriptionProvider
from diva.intelligence.contracts import PreparedAudio, TranscriptionRequest


@asynccontextmanager
async def server(*, status: int = 200, body: object | None = None) -> AsyncIterator[str]:
    app = web.Application()

    async def transcribe(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        reader = await request.multipart()
        fields = {}
        while field := await reader.next():
            fields[field.name] = await field.read()
        assert fields["model"] == b"whisper-1"
        assert fields["response_format"] == b"verbose_json"
        return web.json_response(body, status=status)

    app.router.add_post("/v1/audio/transcriptions", transcribe)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listening = site._server
    assert listening is not None
    port = listening.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/v1/audio/transcriptions"
    finally:
        await runner.cleanup()


def audio(*, duration_ms: int = 1_500) -> tuple[PreparedAudio, ...]:
    return (PreparedAudio("chunk.mp3", "audio/mpeg", BytesIO(b"audio"), 2_000, duration_ms),)


def test_openai_adapter_posts_multipart_and_maps_verbose_segments() -> None:
    async def scenario():
        async with server(
            body={
                "language": "english",
                "segments": [
                    {"start": 0.0, "end": 0.75, "text": " hello "},
                    {"start": 0.75, "end": 1.5, "text": "world"},
                ],
            }
        ) as endpoint:
            provider = OpenAITranscriptionProvider("secret", endpoint=endpoint)
            return provider, await provider.transcribe(audio(), TranscriptionRequest("whisper-1"))

    provider, chunks = asyncio.run(scenario())
    assert "secret" not in repr(provider)
    assert len(chunks) == 1
    assert chunks[0].offset_ms == 2_000 and chunks[0].language == "en"
    assert chunks[0].cost_microunits == 150
    assert [item.text for item in chunks[0].segments] == ["hello", "world"]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ValidationError),
        (429, ExternalServiceUnavailableError),
        (500, ExternalServiceUnavailableError),
    ],
)
def test_openai_adapter_classifies_http_errors(status: int, error: type[Exception]) -> None:
    async def scenario() -> None:
        async with server(status=status, body={"error": "failure"}) as endpoint:
            provider = OpenAITranscriptionProvider("secret", endpoint=endpoint)
            with pytest.raises(error):
                await provider.transcribe(audio(), TranscriptionRequest("whisper-1"))

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("transcription_request", "prepared", "error"),
    [
        (TranscriptionRequest("gpt-4o-transcribe"), audio(), UnsupportedInputError),
        (TranscriptionRequest("whisper-1", diarization=True), audio(), UnsupportedInputError),
        (TranscriptionRequest("whisper-1"), (), ValidationError),
    ],
)
def test_openai_adapter_rejects_unsupported_requests(
    transcription_request, prepared, error
) -> None:
    provider = OpenAITranscriptionProvider("secret")
    with pytest.raises(error):
        asyncio.run(provider.transcribe(prepared, transcription_request))


def test_openai_adapter_rejects_invalid_response_and_size() -> None:
    async def scenario() -> None:
        async with server(body={"segments": []}) as endpoint:
            provider = OpenAITranscriptionProvider("secret", endpoint=endpoint)
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.transcribe(audio(), TranscriptionRequest("whisper-1"))
        async with server(body={"segments": [{"start": 0, "end": 1, "text": "x"}]}) as endpoint:
            provider = OpenAITranscriptionProvider(
                "secret", endpoint=endpoint, max_response_bytes=1
            )
            with pytest.raises(LimitExceededError):
                await provider.transcribe(audio(), TranscriptionRequest("whisper-1"))

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": ""},
        {"api_key": "x", "timeout_seconds": 0},
        {"api_key": "x", "max_response_bytes": 0},
        {"api_key": "x", "cost_microunits_per_minute": -1},
    ],
)
def test_openai_adapter_rejects_invalid_configuration(kwargs) -> None:
    with pytest.raises(ValueError):
        OpenAITranscriptionProvider(**kwargs)
