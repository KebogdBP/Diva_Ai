"""Provider-neutral structured language-model contracts and grounded result types."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from diva.core.errors import ValidationError
from diva.core.identifiers import SegmentId, TranscriptId


class SummaryStyle(StrEnum):
    SHORT = "short"
    DETAILED = "detailed"
    STUDY = "study"
    MEETING = "meeting"


@dataclass(frozen=True, slots=True)
class ModelBudget:
    max_context_characters: int = 24_000
    max_output_tokens: int = 2_000
    max_calls: int = 20
    max_cost_microunits: int = 100_000

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or value <= 0
            for value in (
                self.max_context_characters,
                self.max_output_tokens,
                self.max_calls,
                self.max_cost_microunits,
            )
        ):
            raise ValidationError("model budget limits must be positive integers")


@dataclass(frozen=True, slots=True)
class StructuredModelRequest:
    task: str
    prompt_version: str
    model: str
    system_instructions: str
    input_json: str
    schema_name: str
    schema: Mapping[str, object]
    max_output_tokens: int

    def __post_init__(self) -> None:
        for value in (
            self.task,
            self.prompt_version,
            self.model,
            self.system_instructions,
            self.input_json,
            self.schema_name,
        ):
            if not value.strip():
                raise ValidationError("structured model request fields must not be empty")
        if isinstance(self.max_output_tokens, bool) or self.max_output_tokens <= 0:
            raise ValidationError("model output token limit must be positive")
        object.__setattr__(self, "schema", MappingProxyType(dict(self.schema)))


@dataclass(frozen=True, slots=True)
class StructuredModelResponse:
    data: Mapping[str, object]
    input_tokens: int
    output_tokens: int
    cost_microunits: int

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or value < 0
            for value in (self.input_tokens, self.output_tokens, self.cost_microunits)
        ):
            raise ValidationError("model response usage must be non-negative integers")
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))


class LanguageModelProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    async def complete(self, request: StructuredModelRequest) -> StructuredModelResponse: ...


@dataclass(frozen=True, slots=True)
class ModelUsage:
    input_tokens: int
    output_tokens: int
    cost_microunits: int
    calls: int

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or value < 0
            for value in (self.input_tokens, self.output_tokens, self.cost_microunits, self.calls)
        ):
            raise ValidationError("aggregate model usage must be non-negative integers")

    @classmethod
    def empty(cls) -> ModelUsage:
        return cls(0, 0, 0, 0)

    def add(self, response: StructuredModelResponse) -> ModelUsage:
        return ModelUsage(
            self.input_tokens + response.input_tokens,
            self.output_tokens + response.output_tokens,
            self.cost_microunits + response.cost_microunits,
            self.calls + 1,
        )


@dataclass(frozen=True, slots=True)
class SummaryResult:
    transcript_id: TranscriptId
    style: SummaryStyle
    text: str
    citations: tuple[SegmentId, ...]
    provider: str
    model: str
    prompt_version: str
    usage: ModelUsage

    def __post_init__(self) -> None:
        if not self.text.strip() or not self.citations:
            raise ValidationError("summary must contain text and citations")
        if not self.provider.strip() or not self.model.strip() or not self.prompt_version.strip():
            raise ValidationError("summary provenance must not be empty")
        object.__setattr__(self, "text", self.text.strip())
        object.__setattr__(self, "citations", tuple(dict.fromkeys(self.citations)))


@dataclass(frozen=True, slots=True)
class Chapter:
    title: str
    summary: str
    start_ms: int
    end_ms: int
    citations: tuple[SegmentId, ...]

    def __post_init__(self) -> None:
        if not self.title.strip() or not self.summary.strip() or not self.citations:
            raise ValidationError("chapter must contain title, summary and citations")
        if isinstance(self.start_ms, bool) or self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValidationError("chapter time range is invalid")
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "summary", self.summary.strip())
        object.__setattr__(self, "citations", tuple(dict.fromkeys(self.citations)))


@dataclass(frozen=True, slots=True)
class ChapterResult:
    transcript_id: TranscriptId
    chapters: tuple[Chapter, ...]
    provider: str
    model: str
    prompt_version: str
    usage: ModelUsage

    def __post_init__(self) -> None:
        if not self.chapters:
            raise ValidationError("chapter result must not be empty")
        previous_start = -1
        for chapter in self.chapters:
            if chapter.start_ms < previous_start:
                raise ValidationError("chapters must be chronological")
            previous_start = chapter.start_ms
        object.__setattr__(self, "chapters", tuple(self.chapters))


@dataclass(frozen=True, slots=True)
class GroundedAnswer:
    transcript_id: TranscriptId
    question: str
    found: bool
    answer: str
    citations: tuple[SegmentId, ...]
    provider: str | None
    model: str | None
    prompt_version: str
    usage: ModelUsage

    def __post_init__(self) -> None:
        if not self.question.strip() or not self.answer.strip() or not self.prompt_version.strip():
            raise ValidationError("grounded answer fields must not be empty")
        if self.found and not self.citations:
            raise ValidationError("grounded answer requires citations")
        if not self.found and self.citations:
            raise ValidationError("not-found answer cannot contain citations")
        if (self.provider is None) != (self.model is None):
            raise ValidationError("answer provider and model must be present together")
        object.__setattr__(self, "question", self.question.strip())
        object.__setattr__(self, "answer", self.answer.strip())
        object.__setattr__(self, "citations", tuple(dict.fromkeys(self.citations)))


def require_finite_score(value: float) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValidationError("retrieval score must be finite and non-negative")
    return value
