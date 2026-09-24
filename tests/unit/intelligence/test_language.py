from __future__ import annotations

from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import SegmentId, TranscriptId
from diva.intelligence.language import (
    Chapter,
    GroundedAnswer,
    ModelBudget,
    ModelUsage,
    StructuredModelRequest,
    StructuredModelResponse,
    require_finite_score,
)


def test_model_contracts_copy_mutable_mappings() -> None:
    schema: dict[str, object] = {"type": "object"}
    request = StructuredModelRequest(
        "summary", "v1", "model", "instructions", "{}", "result", schema, 10
    )
    data: dict[str, object] = {"text": "answer"}
    response = StructuredModelResponse(data, 1, 2, 3)
    schema["type"] = "array"
    data["text"] = "changed"

    assert request.schema["type"] == "object"
    assert response.data["text"] == "answer"


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ModelBudget(max_calls=0),
        lambda: StructuredModelResponse({}, -1, 0, 0),
        lambda: Chapter("title", "summary", 2, 1, (SegmentId(UUID(int=1)),)),
        lambda: require_finite_score(float("nan")),
    ],
)
def test_language_contracts_reject_invalid_bounds(factory) -> None:
    with pytest.raises(ValidationError):
        factory()


def test_grounded_answer_enforces_citation_and_provenance_invariants() -> None:
    transcript_id = TranscriptId(UUID("50000000-0000-4000-8000-000000000001"))
    segment_id = SegmentId(UUID("40000000-0000-4000-8000-000000000001"))
    usage = ModelUsage.empty()

    with pytest.raises(ValidationError, match="requires citations"):
        GroundedAnswer(
            transcript_id, "question", True, "answer", (), "provider", "model", "v1", usage
        )
    with pytest.raises(ValidationError, match="cannot contain citations"):
        GroundedAnswer(
            transcript_id,
            "question",
            False,
            "answer",
            (segment_id,),
            None,
            None,
            "v1",
            usage,
        )
    with pytest.raises(ValidationError, match="present together"):
        GroundedAnswer(
            transcript_id, "question", False, "answer", (), "provider", None, "v1", usage
        )
