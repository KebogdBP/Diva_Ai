"""Versioned Advanced AI evaluation profiles and deterministic scorers."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from diva.core.errors import ValidationError


@dataclass(frozen=True, slots=True)
class EvaluationBudget:
    max_input_units: int
    max_output_units: int
    max_cost_microunits: int

    def __post_init__(self) -> None:
        values = (self.max_input_units, self.max_output_units, self.max_cost_microunits)
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values
        ):
            raise ValidationError("evaluation budget values must be non-negative integers")


@dataclass(frozen=True, slots=True)
class EvaluationProfile:
    id: str
    capability: str
    language: str
    evaluator: str
    threshold: float
    expected_terms: tuple[str, ...]
    budget: EvaluationBudget

    def __post_init__(self) -> None:
        if not all(
            value.strip() for value in (self.id, self.capability, self.language, self.evaluator)
        ):
            raise ValidationError("evaluation profile fields must not be empty")
        if not 0 <= self.threshold <= 1:
            raise ValidationError("evaluation threshold must be between zero and one")
        if not self.expected_terms or any(not term.strip() for term in self.expected_terms):
            raise ValidationError("evaluation expected terms must not be empty")


def load_profiles(path: Path) -> tuple[EvaluationProfile, ...]:
    try:
        root = json.loads(path.read_text(encoding="utf-8"))
        version = root["version"]
        raw_profiles = root["profiles"]
        if (
            not isinstance(version, str)
            or not version.strip()
            or not isinstance(raw_profiles, list)
        ):
            raise TypeError
        profiles = tuple(_profile(item) for item in raw_profiles)
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValidationError("advanced evaluation dataset is invalid") from error
    if not profiles or len({profile.id for profile in profiles}) != len(profiles):
        raise ValidationError("evaluation profile IDs must be non-empty and unique")
    return profiles


def expected_term_score(output: str, expected_terms: Sequence[str]) -> float:
    normalized = output.casefold()
    terms = tuple(dict.fromkeys(term.strip().casefold() for term in expected_terms if term.strip()))
    if not terms:
        raise ValidationError("expected term scorer requires terms")
    return sum(term in normalized for term in terms) / len(terms)


def _profile(value: object) -> EvaluationProfile:
    if not isinstance(value, dict):
        raise TypeError
    budget = value["budget"]
    terms = value["expected_terms"]
    if not isinstance(budget, dict) or not isinstance(terms, list):
        raise TypeError
    return EvaluationProfile(
        str(value["id"]),
        str(value["capability"]),
        str(value["language"]),
        str(value["evaluator"]),
        float(value["threshold"]),
        tuple(str(term) for term in terms),
        EvaluationBudget(
            _integer(budget, "max_input_units"),
            _integer(budget, "max_output_units"),
            _integer(budget, "max_cost_microunits"),
        ),
    )


def _integer(value: Mapping[str, object], key: str) -> int:
    item = value[key]
    if not isinstance(item, int) or isinstance(item, bool):
        raise TypeError
    return item
