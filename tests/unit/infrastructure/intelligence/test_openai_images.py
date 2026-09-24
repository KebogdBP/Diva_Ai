from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import ExternalServiceUnavailableError, LimitExceededError, ValidationError
from diva.infrastructure.intelligence.openai_images import OpenAIImageProvider
from diva.intelligence.image_ai import ImageAIRequest, ImageAITask

PNG = b"\x89PNG\r\n\x1a\ncontent"


@asynccontextmanager
async def server(*, status: int = 200, payload: object = None) -> AsyncIterator[str]:
    app = web.Application()

    async def generations(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        body = await request.json()
        assert body == {
            "model": "image-model",
            "prompt": "draw a circle",
            "size": "1024x1024",
            "quality": "medium",
            "n": 1,
        }
        return web.json_response(payload, status=status)

    async def edits(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        body = await request.post()
        assert body["model"] == "image-model"
        assert "transparent PNG" in body["prompt"]
        assert body["background"] == "transparent"
        assert body["image"].filename == "input.png"
        return web.json_response(payload, status=status)

    app.router.add_post("/v1/images/generations", generations)
    app.router.add_post("/v1/images/edits", edits)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listener = site._server
    assert listener is not None
    port = listener.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/v1/images"
    finally:
        await runner.cleanup()


def provider_response() -> dict[str, object]:
    return {
        "data": [{"b64_json": base64.b64encode(PNG).decode()}],
        "usage": {"input_tokens": 12, "output_tokens": 5},
    }


def test_openai_image_adapter_generates_and_edits_with_usage() -> None:
    async def scenario():
        async with server(payload=provider_response()) as endpoint:
            provider = OpenAIImageProvider(
                "secret",
                base_url=endpoint,
                cost_microunits_per_image=123,
            )
            generated = await provider.process(
                ImageAIRequest(ImageAITask.GENERATE, "image-model", "draw a circle")
            )
            edited = await provider.process(
                ImageAIRequest(
                    ImageAITask.REMOVE_BACKGROUND,
                    "image-model",
                    "keep the subject",
                    PNG,
                    "image/png",
                )
            )
            return provider, generated, edited

    provider, generated, edited = asyncio.run(scenario())
    assert "secret" not in repr(provider)
    assert generated.content == edited.content == PNG
    assert (generated.input_units, generated.output_units, generated.cost_microunits) == (
        12,
        5,
        123,
    )


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ValidationError),
        (429, ExternalServiceUnavailableError),
        (500, ExternalServiceUnavailableError),
    ],
)
def test_openai_image_adapter_classifies_errors(status: int, error: type[Exception]) -> None:
    async def scenario() -> None:
        async with server(status=status, payload={"error": "failure"}) as endpoint:
            with pytest.raises(error):
                await OpenAIImageProvider("secret", base_url=endpoint).process(
                    ImageAIRequest(ImageAITask.GENERATE, "image-model", "draw a circle")
                )

    asyncio.run(scenario())


def test_openai_image_adapter_rejects_invalid_or_large_response() -> None:
    async def invalid() -> None:
        async with server(payload={"data": [{"b64_json": "***"}]}) as endpoint:
            with pytest.raises(ExternalServiceUnavailableError):
                await OpenAIImageProvider("secret", base_url=endpoint).process(
                    ImageAIRequest(ImageAITask.GENERATE, "image-model", "draw a circle")
                )

    async def large() -> None:
        async with server(payload=provider_response()) as endpoint:
            with pytest.raises(LimitExceededError):
                await OpenAIImageProvider(
                    "secret", base_url=endpoint, max_response_bytes=1
                ).process(ImageAIRequest(ImageAITask.GENERATE, "image-model", "draw a circle"))

    asyncio.run(invalid())
    asyncio.run(large())
