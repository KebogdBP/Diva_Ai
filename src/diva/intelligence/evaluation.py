"""Deterministic transcription quality metrics for versioned evaluation datasets."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from diva.core.errors import ValidationError

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TranscriptionEvaluation:
    word_error_rate: float
    character_error_rate: float
    latency_ms: int
    cost_microunits: int

    def __post_init__(self) -> None:
        if not 0 <= self.word_error_rate <= 1:
            raise ValidationError("word error rate must be between zero and one")
        if not 0 <= self.character_error_rate <= 1:
            raise ValidationError("character error rate must be between zero and one")
        if isinstance(self.latency_ms, bool) or self.latency_ms < 0:
            raise ValidationError("evaluation latency must be non-negative")
        if isinstance(self.cost_microunits, bool) or self.cost_microunits < 0:
            raise ValidationError("evaluation cost must be non-negative")


def evaluate_transcription(
    reference: str,
    candidate: str,
    *,
    latency_ms: int,
    cost_microunits: int,
) -> TranscriptionEvaluation:
    reference_words = _words(reference)
    candidate_words = _words(candidate)
    reference_characters = tuple("".join(reference_words))
    candidate_characters = tuple("".join(candidate_words))
    if not reference_words or not reference_characters:
        raise ValidationError("evaluation reference must contain text")
    return TranscriptionEvaluation(
        min(1.0, _distance(reference_words, candidate_words) / len(reference_words)),
        min(
            1.0,
            _distance(reference_characters, candidate_characters) / len(reference_characters),
        ),
        latency_ms,
        cost_microunits,
    )


def _words(value: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(_normalized(value)))


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _distance(reference: tuple[str, ...], candidate: tuple[str, ...]) -> int:
    previous = list(range(len(candidate) + 1))
    for reference_index, reference_item in enumerate(reference, start=1):
        current = [reference_index]
        for candidate_index, candidate_item in enumerate(candidate, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[candidate_index] + 1,
                    previous[candidate_index - 1] + (reference_item != candidate_item),
                )
            )
        previous = current
    return previous[-1]
