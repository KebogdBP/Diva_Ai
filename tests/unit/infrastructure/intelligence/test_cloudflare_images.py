from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import ExternalServiceUnavailableError, LimitExceededError, ValidationError
from diva.infrastructure.intelligence.cloudflare_images import CloudflareImageProvider
from diva.intelligence.image_ai import ImageAIRequest, ImageAITask

JPEG = b"\xff\xd8\xffimage"


@asynccontextmanager
async def _server(*, status: int = 200, payload: object = None) -> AsyncIterator[str]:
    app = web.Application()

    async def generate(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        assert request.match_info["account"] == "account"
        assert request.match_info["model"] == "@cf/black-forest-labs/flux-1-schnell"
        body = await request.json()
        assert body == {"prompt": "draw a circle", "steps": 4}
        return web.json_response(payload, status=status)

    app.router.add_post("/{account}/ai/run/{model:.+}", generate)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listener = site._server
    assert listener is not None
    port = listener.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def test_cloudflare_image_adapter_generates_bounded_jpeg() -> None:
    async def scenario():
        async with _server(
            payload={"result": {"image": base64.b64encode(JPEG).decode()}, "success": True}
        ) as endpoint:
            provider = CloudflareImageProvider(
                "secret",
                "account",
                base_url=endpoint,
                cost_microunits_per_image=123,
            )
            response = await provider.process(
                ImageAIRequest(ImageAITask.GENERATE, "route-model", "draw a circle")
            )
            return provider, response

    provider, response = asyncio.run(scenario())
    assert "secret" not in repr(provider)
    assert response.content == JPEG
    assert response.mime_type == "image/jpeg"
    assert response.cost_microunits == 123


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ValidationError),
        (429, ExternalServiceUnavailableError),
        (500, ExternalServiceUnavailableError),
    ],
)
def test_cloudflare_image_adapter_classifies_http_errors(
    status: int, error: type[Exception]
) -> None:
    async def scenario() -> None:
        async with _server(status=status, payload={"error": "failure"}) as endpoint:
            provider = CloudflareImageProvider("secret", "account", base_url=endpoint)
            with pytest.raises(error):
                await provider.process(
                    ImageAIRequest(ImageAITask.GENERATE, "model", "draw a circle")
                )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload",
    [{}, {"result": {}}, {"result": {"image": 1}}, {"result": {"image": "***"}}],
)
def test_cloudflare_image_adapter_rejects_invalid_payload(payload: object) -> None:
    async def scenario() -> None:
        async with _server(payload=payload) as endpoint:
            with pytest.raises(ExternalServiceUnavailableError):
                await CloudflareImageProvider("secret", "account", base_url=endpoint).process(
                    ImageAIRequest(ImageAITask.GENERATE, "model", "draw a circle")
                )

    asyncio.run(scenario())


def test_cloudflare_image_adapter_rejects_edit_and_large_response() -> None:
    provider = CloudflareImageProvider("secret", "account")
    with pytest.raises(ValidationError):
        asyncio.run(
            provider.process(
                ImageAIRequest(
                    ImageAITask.STYLE,
                    "model",
                    "style it",
                    b"image",
                    "image/jpeg",
                )
            )
        )

    async def large() -> None:
        async with _server(payload={"result": {"image": "large"}}) as endpoint:
            with pytest.raises(LimitExceededError):
                await CloudflareImageProvider(
                    "secret", "account", base_url=endpoint, max_response_bytes=1
                ).process(ImageAIRequest(ImageAITask.GENERATE, "model", "draw a circle"))

    asyncio.run(large())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_token": "", "account_id": "account"},
        {"api_token": "x", "account_id": ""},
        {"api_token": "x", "account_id": "account", "timeout_seconds": 0},
        {"api_token": "x", "account_id": "account", "max_response_bytes": 0},
        {"api_token": "x", "account_id": "account", "cost_microunits_per_image": -1},
    ],
)
def test_cloudflare_image_adapter_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        CloudflareImageProvider(**kwargs)  # type: ignore[arg-type]
