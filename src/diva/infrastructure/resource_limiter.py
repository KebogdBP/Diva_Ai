"""Single-process resource-class concurrency limits for the MVP runtime."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from diva.core.capabilities import ResourceClass
from diva.core.errors import ValidationError


class InProcessResourceLimiter:
    def __init__(self, limits: Mapping[ResourceClass, int]) -> None:
        if not limits or any(value <= 0 for value in limits.values()):
            raise ValidationError("resource concurrency limits must be positive")
        self._semaphores = {
            resource_class: asyncio.Semaphore(limit) for resource_class, limit in limits.items()
        }

    @asynccontextmanager
    async def acquire(self, resource_class: ResourceClass) -> AsyncIterator[None]:
        try:
            semaphore = self._semaphores[resource_class]
        except KeyError as error:
            raise ValidationError("resource class has no concurrency limit") from error
        async with semaphore:
            yield
