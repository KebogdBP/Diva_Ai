"""Versioned feature-flagged provider routing with bounded fallback."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from diva.core.errors import (
    CapabilityDisabledError,
    ExternalServiceUnavailableError,
    ValidationError,
)
from diva.intelligence.chat import ChatModelProvider, ChatModelRequest, ChatModelResponse
from diva.intelligence.language import (
    LanguageModelProvider,
    StructuredModelRequest,
    StructuredModelResponse,
)


@dataclass(frozen=True, slots=True)
class LanguageModelRoute:
    id: str
    provider: LanguageModelProvider
    tasks: frozenset[str]
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.provider.provider_id.strip():
            raise ValidationError("language model route provenance must not be empty")
        if not self.tasks or any(not task.strip() for task in self.tasks):
            raise ValidationError("language model route tasks must not be empty")


class VersionedLanguageModelRouter:
    """Try enabled routes in order; fallback only on transient provider failures."""

    def __init__(self, version: str, routes: Iterable[LanguageModelRoute]) -> None:
        normalized_version = version.strip()
        route_tuple = tuple(routes)
        if not normalized_version:
            raise ValidationError("provider routing version must not be empty")
        if not route_tuple:
            raise ValidationError("provider routing table must not be empty")
        ids = [route.id for route in route_tuple]
        if len(ids) != len(set(ids)):
            raise ValidationError("provider route IDs must be unique")
        self._version = normalized_version
        self._routes = route_tuple

    @property
    def provider_id(self) -> str:
        return f"router:{self._version}"

    async def complete(self, request: StructuredModelRequest) -> StructuredModelResponse:
        candidates = [
            route for route in self._routes if route.enabled and request.task in route.tasks
        ]
        if not candidates:
            raise CapabilityDisabledError("no enabled provider route for this AI task")
        last_error: ExternalServiceUnavailableError | None = None
        for route in candidates:
            try:
                return await route.provider.complete(request)
            except ExternalServiceUnavailableError as error:
                last_error = error
        if last_error is None:  # Defensive: candidates are non-empty above.
            raise CapabilityDisabledError("no provider route was executed")
        raise last_error


@dataclass(frozen=True, slots=True)
class ChatModelRoute:
    id: str
    provider: ChatModelProvider
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.provider.provider_id.strip():
            raise ValidationError("chat model route provenance must not be empty")


class VersionedChatModelRouter:
    """Try conversational providers in order and fall back on provider failures."""

    def __init__(self, version: str, routes: Iterable[ChatModelRoute]) -> None:
        normalized_version = version.strip()
        route_tuple = tuple(routes)
        if not normalized_version:
            raise ValidationError("chat provider routing version must not be empty")
        if not route_tuple:
            raise ValidationError("chat provider routing table must not be empty")
        ids = [route.id for route in route_tuple]
        if len(ids) != len(set(ids)):
            raise ValidationError("chat provider route IDs must be unique")
        self._version = normalized_version
        self._routes = route_tuple

    @property
    def provider_id(self) -> str:
        return f"chat-router:{self._version}"

    async def complete_chat(self, request: ChatModelRequest) -> ChatModelResponse:
        candidates = [route for route in self._routes if route.enabled]
        if not candidates:
            raise CapabilityDisabledError("no enabled provider route for direct chat")
        last_error: ExternalServiceUnavailableError | None = None
        for route in candidates:
            try:
                return await route.provider.complete_chat(request)
            except ExternalServiceUnavailableError as error:
                last_error = error
        if last_error is None:
            raise CapabilityDisabledError("no direct chat provider route was executed")
        raise last_error
