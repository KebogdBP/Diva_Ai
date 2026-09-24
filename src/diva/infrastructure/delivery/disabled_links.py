"""Explicit fallback when no public artifact endpoint is configured."""

from __future__ import annotations

from diva.core.artifacts import Artifact
from diva.core.errors import TemporaryUnavailableError


class DisabledTemporaryLinkProvider:
    async def create_link(self, artifact: Artifact) -> str:
        raise TemporaryUnavailableError("temporary artifact links are not configured")
