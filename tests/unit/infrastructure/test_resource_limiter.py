from __future__ import annotations

import asyncio

import pytest

from diva.core.capabilities import ResourceClass
from diva.core.errors import ValidationError
from diva.infrastructure.resource_limiter import InProcessResourceLimiter


def test_resource_limiter_serializes_same_class() -> None:
    async def scenario() -> list[str]:
        limiter = InProcessResourceLimiter({ResourceClass.CPU_MEDIA: 1})
        events: list[str] = []

        async def work(name: str) -> None:
            async with limiter.acquire(ResourceClass.CPU_MEDIA):
                events.append(f"{name}:start")
                await asyncio.sleep(0.01)
                events.append(f"{name}:end")

        await asyncio.gather(work("a"), work("b"))
        return events

    assert asyncio.run(scenario()) == ["a:start", "a:end", "b:start", "b:end"]


@pytest.mark.parametrize("limits", [{}, {ResourceClass.CPU_MEDIA: 0}])
def test_resource_limiter_rejects_invalid_limits(limits) -> None:
    with pytest.raises(ValidationError):
        InProcessResourceLimiter(limits)


def test_resource_limiter_requires_configured_class() -> None:
    limiter = InProcessResourceLimiter({ResourceClass.NETWORK: 1})

    async def scenario() -> None:
        async with limiter.acquire(ResourceClass.CPU_MEDIA):
            pass

    with pytest.raises(ValidationError):
        asyncio.run(scenario())
