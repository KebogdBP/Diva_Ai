from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
)
from diva.infrastructure.intelligence.openai_chat import (
    OpenAICompatibleStructuredLanguageModel,
)
from diva.intelligence.language import StructuredModelRequest


def _request() -> StructuredModelRequest:
    return StructuredModelRequest(
        "summary",
        "v1",
        "ignored-by-route",
        "Return JSON.",
        '{"text":"input"}',
        "summary",
        {"type": "object", "properties": {"text": {"type": "string"}}},
        100,
    )


@asynccontextmanager
async def _server(
    *,
    status: int = 200,
    payload: object = None,
    expected_reasoning: object = None,
) -> AsyncIterator[str]:
    app = web.Application()

    async def completions(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        body = await request.json()
        assert body["model"] == "provider-model"
        assert "exact JSON Schema" in body["messages"][0]["content"]
        assert '"properties":{"text":{"type":"string"}}' in body["messages"][0]["content"]
        assert body["messages"][1]["content"] == '{"text":"input"}'
        assert body["response_format"]["json_schema"]["strict"] is True
        assert body.get("reasoning") == expected_reasoning
        return web.json_response(payload, status=status)

    app.router.add_post("/chat", completions)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listener = site._server
    assert listener is not None
    port = listener.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/chat"
    finally:
        await runner.cleanup()


def test_compatible_chat_maps_structured_response_and_usage() -> None:
    async def scenario():
        async with _server(
            payload={
                "choices": [{"message": {"content": '{"text":"ok"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            }
        ) as endpoint:
            provider = OpenAICompatibleStructuredLanguageModel(
                "secret",
                provider_id="groq",
                endpoint=endpoint,
                model="provider-model",
                input_microunits_per_million_tokens=100_000,
                output_microunits_per_million_tokens=200_000,
            )
            return provider, await provider.complete(_request())

    provider, response = asyncio.run(scenario())
    assert provider.provider_id == "groq"
    assert "secret" not in repr(provider)
    assert response.data == {"text": "ok"}
    assert (response.input_tokens, response.output_tokens, response.cost_microunits) == (10, 4, 2)


def test_compatible_chat_requests_bounded_hidden_reasoning() -> None:
    async def scenario() -> None:
        async with _server(
            payload={"choices": [{"message": {"content": '{"text":"ok"}'}}]},
            expected_reasoning={"effort": "low", "exclude": True},
        ) as endpoint:
            provider = OpenAICompatibleStructuredLanguageModel(
                "secret",
                provider_id="openrouter-deepseek",
                endpoint=endpoint,
                model="provider-model",
                reasoning_effort="low",
            )
            await provider.complete(_request())

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [400, 401, 429, 500])
def test_compatible_chat_treats_http_errors_as_route_failures(status: int) -> None:
    async def scenario() -> None:
        async with _server(status=status, payload={"error": "failure"}) as endpoint:
            provider = OpenAICompatibleStructuredLanguageModel(
                "secret", provider_id="gemini", endpoint=endpoint, model="provider-model"
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.complete(_request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": "bad-json"}}]},
        {"choices": [{"message": {"content": "[]"}}]},
        {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": True},
        },
    ],
)
def test_compatible_chat_rejects_invalid_payload(payload: object) -> None:
    async def scenario() -> None:
        async with _server(payload=payload) as endpoint:
            provider = OpenAICompatibleStructuredLanguageModel(
                "secret", provider_id="cloudflare", endpoint=endpoint, model="provider-model"
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.complete(_request())

    asyncio.run(scenario())


def test_compatible_chat_bounds_response() -> None:
    async def scenario() -> None:
        async with _server(payload={"large": "payload"}) as endpoint:
            provider = OpenAICompatibleStructuredLanguageModel(
                "secret",
                provider_id="groq",
                endpoint=endpoint,
                model="provider-model",
                max_response_bytes=1,
            )
            with pytest.raises(LimitExceededError):
                await provider.complete(_request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": ""},
        {"api_key": "x", "provider_id": ""},
        {"api_key": "x", "timeout_seconds": 0},
        {"api_key": "x", "max_response_bytes": 0},
        {"api_key": "x", "input_microunits_per_million_tokens": -1},
        {"api_key": "x", "reasoning_effort": " "},
    ],
)
def test_compatible_chat_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    values = {"provider_id": "test", "endpoint": "http://example.test", "model": "m"}
    values.update(kwargs)
    with pytest.raises(ValueError):
        OpenAICompatibleStructuredLanguageModel(**values)  # type: ignore[arg-type]
