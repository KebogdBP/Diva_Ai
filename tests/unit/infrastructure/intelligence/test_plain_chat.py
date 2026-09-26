from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import ExternalServiceUnavailableError
from diva.infrastructure.intelligence.openai_chat import OpenAICompatibleChatModel
from diva.intelligence.chat import ChatMessage, ChatModelRequest, ChatRole


def _request() -> ChatModelRequest:
    return ChatModelRequest(
        "You are Diva.",
        (
            ChatMessage(ChatRole.USER, "Привет"),
            ChatMessage(ChatRole.ASSISTANT, "Привет!"),
            ChatMessage(ChatRole.USER, "Как дела?"),
        ),
        100,
    )


@asynccontextmanager
async def _server(
    *,
    status: int = 200,
    payload: object = None,
    expected_reasoning_effort: str | None = None,
) -> AsyncIterator[str]:
    app = web.Application()

    async def completions(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        body = await request.json()
        assert body["model"] == "provider-model"
        assert body["messages"][0] == {"role": "system", "content": "You are Diva."}
        assert body["messages"][-1] == {"role": "user", "content": "Как дела?"}
        assert "response_format" not in body
        assert body.get("reasoning_effort") == expected_reasoning_effort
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


def test_plain_chat_maps_text_and_usage() -> None:
    async def scenario():
        async with _server(
            payload={
                "choices": [{"message": {"content": " Всё отлично 💜 "}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            }
        ) as endpoint:
            provider = OpenAICompatibleChatModel(
                "secret", provider_id="groq", endpoint=endpoint, model="provider-model"
            )
            return provider, await provider.complete_chat(_request())

    provider, response = asyncio.run(scenario())
    assert provider.provider_id == "groq"
    assert response.text == "Всё отлично 💜"
    assert (response.input_tokens, response.output_tokens) == (20, 5)


def test_plain_chat_can_request_low_reasoning_effort() -> None:
    async def scenario() -> None:
        async with _server(
            payload={"choices": [{"message": {"content": "ok"}}]},
            expected_reasoning_effort="low",
        ) as endpoint:
            provider = OpenAICompatibleChatModel(
                "secret",
                provider_id="groq",
                endpoint=endpoint,
                model="provider-model",
                reasoning_effort="low",
            )
            await provider.complete_chat(_request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": None}}]},
        {"choices": [{"message": {"content": "  "}}]},
        {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": True}},
    ],
)
def test_plain_chat_rejects_invalid_payload(payload: object) -> None:
    async def scenario() -> None:
        async with _server(payload=payload) as endpoint:
            provider = OpenAICompatibleChatModel(
                "secret", provider_id="groq", endpoint=endpoint, model="provider-model"
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.complete_chat(_request())

    asyncio.run(scenario())


def test_plain_chat_treats_rejection_as_route_failure() -> None:
    async def scenario() -> None:
        async with _server(status=429, payload={"error": "limited"}) as endpoint:
            provider = OpenAICompatibleChatModel(
                "secret", provider_id="groq", endpoint=endpoint, model="provider-model"
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await provider.complete_chat(_request())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": ""},
        {"api_key": "x", "provider_id": ""},
        {"api_key": "x", "timeout_seconds": 0},
        {"api_key": "x", "max_response_bytes": 0},
        {"api_key": "x", "reasoning_effort": " "},
    ],
)
def test_plain_chat_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    values = {"provider_id": "test", "endpoint": "http://example.test", "model": "m"}
    values.update(kwargs)
    with pytest.raises(ValueError):
        OpenAICompatibleChatModel(**values)  # type: ignore[arg-type]
