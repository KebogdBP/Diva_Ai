"""Bounded image-AI contracts, feature routing and budget enforcement."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.core.errors import (
    CapabilityDisabledError,
    ExternalServiceUnavailableError,
    LimitExceededError,
    ValidationError,
)


class ImageAITask(StrEnum):
    UPSCALE = "upscale"
    REMOVE_BACKGROUND = "remove_background"
    STYLE = "style"
    GENERATE = "generate"


@dataclass(frozen=True, slots=True)
class ImageAIRequest:
    task: ImageAITask
    model: str
    prompt: str
    input_image: bytes | None = None
    input_mime_type: str | None = None
    size: str = "1024x1024"
    quality: str = "medium"

    def __post_init__(self) -> None:
        if not self.model.strip() or not self.prompt.strip():
            raise ValidationError("image AI model and prompt must not be empty")
        if (self.input_image is None) != (self.input_mime_type is None):
            raise ValidationError("image AI input bytes and MIME type must be present together")
        if self.task is ImageAITask.GENERATE and self.input_image is not None:
            raise ValidationError("image generation does not accept an input image")
        if self.task is not ImageAITask.GENERATE and not self.input_image:
            raise ValidationError("image edit task requires a non-empty input image")
        if self.input_mime_type is not None and self.input_mime_type not in {
            "image/jpeg",
            "image/png",
            "image/webp",
        }:
            raise ValidationError("image AI input MIME type is unsupported")


@dataclass(frozen=True, slots=True)
class ImageAIResponse:
    content: bytes
    mime_type: str
    provider: str
    model: str
    input_units: int
    output_units: int
    cost_microunits: int

    def __post_init__(self) -> None:
        if not self.content or self.mime_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise ValidationError("image AI response must contain a supported image")
        if not self.provider.strip() or not self.model.strip():
            raise ValidationError("image AI response provenance must not be empty")
        values = (self.input_units, self.output_units, self.cost_microunits)
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values
        ):
            raise ValidationError("image AI usage must use non-negative integers")


class ImageAIProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    async def process(self, request: ImageAIRequest) -> ImageAIResponse: ...


@dataclass(frozen=True, slots=True)
class ImageProviderRoute:
    id: str
    provider: ImageAIProvider
    tasks: frozenset[ImageAITask]
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.tasks:
            raise ValidationError("image provider route must have an ID and tasks")


class VersionedImageAIRouter:
    def __init__(self, version: str, routes: Iterable[ImageProviderRoute]) -> None:
        self._version = version.strip()
        self._routes = tuple(routes)
        if not self._version or not self._routes:
            raise ValidationError("image provider routing version and routes are required")
        if len({route.id for route in self._routes}) != len(self._routes):
            raise ValidationError("image provider route IDs must be unique")

    @property
    def provider_id(self) -> str:
        return f"router:{self._version}"

    async def process(self, request: ImageAIRequest) -> ImageAIResponse:
        candidates = [
            route for route in self._routes if route.enabled and request.task in route.tasks
        ]
        if not candidates:
            raise CapabilityDisabledError("no enabled provider route for this image AI task")
        last_error: ExternalServiceUnavailableError | None = None
        for route in candidates:
            try:
                return await route.provider.process(request)
            except ExternalServiceUnavailableError as error:
                last_error = error
        if last_error is None:
            raise CapabilityDisabledError("no image provider route was executed")
        raise last_error


@dataclass(frozen=True, slots=True)
class ImageAIBudget:
    max_input_bytes: int = 20 * 1024 * 1024
    max_output_bytes: int = 20 * 1024 * 1024
    max_prompt_characters: int = 4_000
    max_cost_microunits: int = 500_000

    def __post_init__(self) -> None:
        values = (
            self.max_input_bytes,
            self.max_output_bytes,
            self.max_prompt_characters,
            self.max_cost_microunits,
        )
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in values
        ):
            raise ValidationError("image AI budget values must be positive integers")


class ImageAIService:
    def __init__(
        self,
        provider: ImageAIProvider,
        *,
        model: str,
        budget: ImageAIBudget = ImageAIBudget(),
    ) -> None:
        if not model.strip():
            raise ValidationError("image AI model must not be empty")
        self._provider = provider
        self._model = model.strip()
        self._budget = budget

    async def process(
        self,
        task: ImageAITask,
        *,
        prompt: str,
        input_image: bytes | None = None,
        input_mime_type: str | None = None,
    ) -> ImageAIResponse:
        normalized_prompt = prompt.strip()
        if not normalized_prompt or len(normalized_prompt) > self._budget.max_prompt_characters:
            raise LimitExceededError("image AI prompt is empty or exceeds its budget")
        if input_image is not None and len(input_image) > self._budget.max_input_bytes:
            raise LimitExceededError("image AI input exceeds its byte budget")
        response = await self._provider.process(
            ImageAIRequest(
                task,
                self._model,
                normalized_prompt,
                input_image,
                input_mime_type,
            )
        )
        if len(response.content) > self._budget.max_output_bytes:
            raise LimitExceededError("image AI output exceeds its byte budget")
        if response.cost_microunits > self._budget.max_cost_microunits:
            raise LimitExceededError("image AI output exceeds its cost budget")
        return response
