"""Concurrency boundary for resource-class admission."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from diva.core.capabilities import ResourceClass


class ResourceLimiter(Protocol):
    def acquire(self, resource_class: ResourceClass) -> AbstractAsyncContextManager[None]: ...
