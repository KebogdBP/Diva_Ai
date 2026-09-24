from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
    ValidationError,
)
from diva.infrastructure.intelligence.openai_responses import OpenAIStructuredLanguageModel
from diva.intelligence.language import StructuredModelRequest


def request() -> StructuredModelRequest:
    return StructuredModelRequest(
        "summary",
        "v1",
        "gpt-6-luna",
        "Return structured JSON.",
        '{"value":"untrusted"}',
        "summary",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
        100,
    )


@asynccontextmanager
async def server(*, status: int = 200, payload: object = None) -> AsyncIterator[str]:
    app = web.Application()

    async def responses(http_request: web.Request) -> web.Response:
        assert http_request.headers["Authorization"] == "Bearer secret"
        body = await http_request.json()
        assert body["store"] is False
        assert body["text"]["format"]["strict"] is True
        assert body["input"] == '{"value":"untrusted"}'
        return web.json_response(payload, status=status)

    app.router.add_post("/v1/responses", responses)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listening = site._server
    assert listening is not None
    port = listening.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/v1/responses"
    finally:
        await runner.cleanup()


def test_openai_responses_adapter_maps_structured_output_usage_and_cost() -> None:
    async def scenario():
        async with server(
            payload={
                "status": "completed",
                "output_text": '{"text":"summary"}',
                "usage": {"input_tokens": 10, "output_tokens": 4},
            }
        ) as endpoint:
            provider = OpenAIStructuredLanguageModel("secret", endpoint=endpoint)
            return provider, await provider.complete(request())

    provider, response = asyncio.run(scenario())
    assert "secret" not in repr(provider)
    assert response.data == {"text": "summary"}
    assert (response.input_tokens, response.output_tokens, response.cost_microunits) == (10, 4, 3)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ValidationError),
        (429, ExternalServiceUnavailableError),
        (500, ExternalServiceUnavailableError),
    ],
)
def test_openai_responses_adapter_classifies_http_errors(
    status: int,
    error: type[Exception],
) -> None:
    async def scenario() -> None:
        async with server(status=status, payload={"error": "failure"}) as endpoint:
            provider = OpenAIStructuredLanguageModel("secret", endpoint=endpoint)
            with pytest.raises(error):
                await provider.complete(request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"status": "incomplete", "output_text": "{}", "usage": {}},
        {"status": "completed", "output_text": "bad", "usage": {}},
        {
            "status": "completed",
            "output_text": "[]",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
        {
            "status": "completed",
            "output_text": "{}",
            "usage": {"input_tokens": True, "output_tokens": 1},
        },
    ],
)
def test_openai_responses_adapter_rejects_invalid_provider_payload(payload) -> None:
    async def scenario() -> None:
        async with server(payload=payload) as endpoint:
            provider = OpenAIStructuredLanguageModel("secret", endpoint=endpoint)
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.complete(request())

    asyncio.run(scenario())


def test_openai_responses_adapter_bounds_response_size() -> None:
    async def scenario() -> None:
        async with server(payload={"large": "payload"}) as endpoint:
            provider = OpenAIStructuredLanguageModel(
                "secret", endpoint=endpoint, max_response_bytes=1
            )
            with pytest.raises(LimitExceededError):
                await provider.complete(request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": ""},
        {"api_key": "x", "timeout_seconds": 0},
        {"api_key": "x", "max_response_bytes": 0},
        {"api_key": "x", "input_microunits_per_million_tokens": -1},
        {"api_key": "x", "output_microunits_per_million_tokens": -1},
    ],
)
def test_openai_responses_adapter_rejects_invalid_configuration(kwargs) -> None:
    with pytest.raises(ValueError):
        OpenAIStructuredLanguageModel(**kwargs)
