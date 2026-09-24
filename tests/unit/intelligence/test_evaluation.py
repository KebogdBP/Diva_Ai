from __future__ import annotations

import json
from pathlib import Path

import pytest

from diva.core.errors import ValidationError
from diva.intelligence.evaluation import TranscriptionEvaluation, evaluate_transcription

DATASET = Path(__file__).parents[2] / "fixtures" / "transcription" / "evaluation-v1.json"


def test_fixed_dataset_contains_russian_english_and_mixed_cases() -> None:
    payload = json.loads(DATASET.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert {case["language"] for case in payload["cases"]} == {"ru", "en", "mul"}
    assert all(case["reference"].strip() for case in payload["cases"])


def test_transcription_metrics_normalize_case_punctuation_and_unicode() -> None:
    exact = evaluate_transcription(
        "Привет, WORLD!",
        "привет world",
        latency_ms=10,
        cost_microunits=20,
    )
    changed = evaluate_transcription(
        "one two three",
        "one four",
        latency_ms=30,
        cost_microunits=40,
    )
    assert exact == TranscriptionEvaluation(0, 0, 10, 20)
    assert changed.word_error_rate == pytest.approx(2 / 3)
    assert 0 < changed.character_error_rate <= 1


@pytest.mark.parametrize(
    "build",
    [
        lambda: evaluate_transcription(" ", "x", latency_ms=0, cost_microunits=0),
        lambda: TranscriptionEvaluation(-1, 0, 0, 0),
        lambda: TranscriptionEvaluation(0, 2, 0, 0),
        lambda: TranscriptionEvaluation(0, 0, True, 0),
        lambda: TranscriptionEvaluation(0, 0, 0, -1),
    ],
)
def test_evaluation_rejects_invalid_inputs(build) -> None:
    with pytest.raises(ValidationError):
        build()
