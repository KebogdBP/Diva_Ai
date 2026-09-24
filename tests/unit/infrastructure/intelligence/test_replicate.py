from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import ExternalServiceUnavailableError, LimitExceededError, ValidationError
from diva.infrastructure.intelligence.replicate import ReplicateImageProvider
from diva.intelligence.image_ai import ImageAIRequest, ImageAITask

PNG = b"\x89PNG\r\n\x1a\nresult"


@asynccontextmanager
async def _server(
    *,
    create_status: int = 200,
    prediction_status: str = "starting",
    output_status: int = 200,
    invalid_json: bool = False,
    output_type: str = "image/png",
) -> AsyncIterator[str]:
    app = web.Application()
    base = ""

    async def create(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        body = await request.json()
        assert body["input"]["output_format"] == "png"
        if request.match_info["model"] == "edit/model":
            encoded = base64.b64encode(b"input").decode()
            assert body["input"]["image_input"] == [f"data:image/png;base64,{encoded}"]
        if invalid_json:
            return web.Response(text="bad-json", content_type="application/json")
        return web.json_response(
            {
                "status": prediction_status,
                "urls": {"get": f"{base}/prediction"},
                "output": f"{base}/output" if prediction_status == "succeeded" else None,
            },
            status=create_status,
        )

    async def prediction(request: web.Request) -> web.Response:
        return web.json_response({"status": "succeeded", "output": [f"{base}/output"]})

    async def output(request: web.Request) -> web.Response:
        return web.Response(body=PNG, status=output_status, content_type=output_type)

    app.router.add_post("/models/{model:.+}/predictions", create)
    app.router.add_get("/prediction", prediction)
    app.router.add_get("/output", output)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    listener = site._server
    assert listener is not None
    port = listener.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    try:
        yield base
    finally:
        await runner.cleanup()


def test_replicate_generates_and_edits_with_polling() -> None:
    async def scenario():
        async with _server() as base:
            provider = ReplicateImageProvider(
                "secret",
                base_url=base,
                generation_model="generation/model",
                edit_model="edit/model",
                poll_interval_seconds=0.001,
                cost_microunits_per_image=123,
            )
            generated = await provider.process(
                ImageAIRequest(ImageAITask.GENERATE, "route-model", "draw a circle")
            )
            edited = await provider.process(
                ImageAIRequest(
                    ImageAITask.REMOVE_BACKGROUND,
                    "route-model",
                    "keep subject",
                    b"input",
                    "image/png",
                )
            )
            return provider, generated, edited

    provider, generated, edited = asyncio.run(scenario())
    assert "secret" not in repr(provider)
    assert generated.content == edited.content == PNG
    assert generated.model == "generation/model"
    assert edited.model == "edit/model"
    assert generated.cost_microunits == 123


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ValidationError),
        (429, ExternalServiceUnavailableError),
        (500, ExternalServiceUnavailableError),
    ],
)
def test_replicate_classifies_create_errors(status: int, error: type[Exception]) -> None:
    async def scenario() -> None:
        async with _server(create_status=status) as base:
            provider = ReplicateImageProvider("secret", base_url=base)
            with pytest.raises(error):
                await provider.process(ImageAIRequest(ImageAITask.GENERATE, "model", "draw"))

    asyncio.run(scenario())


@pytest.mark.parametrize("prediction_status", ["failed", "canceled"])
def test_replicate_rejects_failed_predictions(prediction_status: str) -> None:
    async def scenario() -> None:
        async with _server(prediction_status=prediction_status) as base:
            with pytest.raises(ValidationError):
                await ReplicateImageProvider("secret", base_url=base).process(
                    ImageAIRequest(ImageAITask.GENERATE, "model", "draw")
                )

    asyncio.run(scenario())


def test_replicate_rejects_invalid_json_and_large_output() -> None:
    async def invalid() -> None:
        async with _server(invalid_json=True) as base:
            with pytest.raises(ExternalServiceUnavailableError):
                await ReplicateImageProvider("secret", base_url=base).process(
                    ImageAIRequest(ImageAITask.GENERATE, "model", "draw")
                )

    async def large() -> None:
        async with _server(prediction_status="succeeded") as base:
            with pytest.raises(LimitExceededError):
                await ReplicateImageProvider("secret", base_url=base, max_response_bytes=1).process(
                    ImageAIRequest(ImageAITask.GENERATE, "model", "draw")
                )

    asyncio.run(invalid())
    asyncio.run(large())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_token": ""},
        {"api_token": "x", "timeout_seconds": 0},
        {"api_token": "x", "max_response_bytes": 0},
        {"api_token": "x", "poll_interval_seconds": 0},
        {"api_token": "x", "max_poll_attempts": 0},
        {"api_token": "x", "cost_microunits_per_image": -1},
    ],
)
def test_replicate_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        ReplicateImageProvider(**kwargs)  # type: ignore[arg-type]
