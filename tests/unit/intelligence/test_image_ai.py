from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from diva.core.errors import (
    CapabilityDisabledError,
    ExternalServiceUnavailableError,
    LimitExceededError,
    ValidationError,
)
from diva.intelligence.image_ai import (
    ImageAIBudget,
    ImageAIRequest,
    ImageAIResponse,
    ImageAIService,
    ImageAITask,
    ImageProviderRoute,
    VersionedImageAIRouter,
)

PNG = b"\x89PNG\r\n\x1a\ncontent"


@dataclass
class Provider:
    provider_id: str
    outcome: ImageAIResponse | Exception
    calls: int = 0

    async def process(self, request: ImageAIRequest) -> ImageAIResponse:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def response(*, cost: int = 10, content: bytes = PNG) -> ImageAIResponse:
    return ImageAIResponse(content, "image/png", "provider", "image-model", 1, 1, cost)


def test_image_router_falls_back_and_can_disable_task() -> None:
    primary = Provider("primary", ExternalServiceUnavailableError("down"))
    fallback = Provider("fallback", response())
    router = VersionedImageAIRouter(
        "images-v1",
        (
            ImageProviderRoute("primary", primary, frozenset({ImageAITask.GENERATE})),
            ImageProviderRoute("fallback", fallback, frozenset({ImageAITask.GENERATE})),
        ),
    )
    request = ImageAIRequest(ImageAITask.GENERATE, "model", "draw a circle")

    assert asyncio.run(router.process(request)).content == PNG
    assert (primary.calls, fallback.calls) == (1, 1)
    assert router.provider_id == "router:images-v1"

    disabled = VersionedImageAIRouter(
        "v2",
        (ImageProviderRoute("off", fallback, frozenset({ImageAITask.GENERATE}), False),),
    )
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(disabled.process(request))


def test_image_service_supports_all_tasks_and_enforces_budgets() -> None:
    for task in ImageAITask:
        provider = Provider("provider", response())
        service = ImageAIService(provider, model="image-model")
        kwargs = (
            {}
            if task is ImageAITask.GENERATE
            else {"input_image": PNG, "input_mime_type": "image/png"}
        )
        assert asyncio.run(service.process(task, prompt="safe prompt", **kwargs)).content == PNG

    with pytest.raises(LimitExceededError, match="input"):
        asyncio.run(
            ImageAIService(
                Provider("provider", response()),
                model="model",
                budget=ImageAIBudget(max_input_bytes=1),
            ).process(
                ImageAITask.STYLE,
                prompt="style",
                input_image=PNG,
                input_mime_type="image/png",
            )
        )
    with pytest.raises(LimitExceededError, match="cost"):
        asyncio.run(
            ImageAIService(
                Provider("provider", response(cost=11)),
                model="model",
                budget=ImageAIBudget(max_cost_microunits=10),
            ).process(ImageAITask.GENERATE, prompt="generate")
        )


@pytest.mark.parametrize(
    "build",
    [
        lambda: ImageAIRequest(ImageAITask.GENERATE, "", "prompt"),
        lambda: ImageAIRequest(ImageAITask.GENERATE, "model", "prompt", PNG, "image/png"),
        lambda: ImageAIRequest(ImageAITask.STYLE, "model", "prompt"),
        lambda: ImageAIRequest(ImageAITask.STYLE, "model", "prompt", PNG, "image/gif"),
        lambda: ImageAIResponse(b"", "image/png", "p", "m", 0, 0, 0),
        lambda: ImageAIResponse(PNG, "image/png", "p", "m", 0, 0, 1.5),
        lambda: ImageAIBudget(max_output_bytes=0),
    ],
)
def test_image_ai_contracts_reject_invalid_values(build) -> None:
    with pytest.raises(ValidationError):
        build()
