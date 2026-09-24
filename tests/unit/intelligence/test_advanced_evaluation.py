from pathlib import Path

import pytest

from diva.core.errors import ValidationError
from diva.intelligence.advanced_evaluation import expected_term_score, load_profiles

FIXTURE = Path(__file__).parents[2] / "fixtures" / "advanced_ai_evaluation_v1.json"


def test_every_advanced_capability_has_versioned_budget_and_threshold() -> None:
    profiles = load_profiles(FIXTURE)
    capabilities = {profile.capability for profile in profiles}

    assert capabilities == {
        "advanced.ocr",
        "advanced.understand",
        "advanced.compare",
        "advanced.extract",
        "advanced.upscale",
        "advanced.remove_background",
        "advanced.style",
        "advanced.generate",
    }
    assert all(profile.threshold >= 0.8 for profile in profiles)
    assert all(profile.budget.max_cost_microunits >= 0 for profile in profiles)


def test_expected_term_evaluator_is_case_insensitive_and_threshold_ready() -> None:
    profiles = load_profiles(FIXTURE)
    profile = next(item for item in profiles if item.capability == "advanced.extract")
    output = '{"invoice_number":"42","total":"100 RUB"}'

    assert expected_term_score(output, profile.expected_terms) == profile.threshold == 1.0


def test_evaluation_loader_rejects_invalid_dataset(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"version":"v1","profiles":[]}', encoding="utf-8")
    with pytest.raises(ValidationError):
        load_profiles(invalid)
    with pytest.raises(ValidationError):
        expected_term_score("output", ())
