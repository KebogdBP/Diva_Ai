from __future__ import annotations

import pytest

from diva.core.errors import ValidationError
from diva.intelligence.retrieval import TranscriptIndex


def test_retrieval_ranks_rare_terms_deterministically(transcript_factory) -> None:
    transcript = transcript_factory(
        texts=(
            "deployment health check passed",
            "deployment started",
            "meeting budget approved",
        )
    )
    hits = TranscriptIndex(transcript).search("deployment health", limit=2)
    assert [hit.segment.index for hit in hits] == [0, 1]
    assert hits[0].score > hits[1].score > 0


def test_retrieval_enforces_context_budget_and_returns_no_lexical_match(
    transcript_factory,
) -> None:
    transcript = transcript_factory(texts=("alpha " * 20, "beta short"))
    assert TranscriptIndex(transcript).search("unknown") == ()
    assert TranscriptIndex(transcript).search("alpha", max_characters=10) == ()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"query": " "},
        {"query": "word", "limit": 0},
        {"query": "word", "max_characters": 0},
    ],
)
def test_retrieval_rejects_invalid_queries_and_limits(transcript_factory, kwargs) -> None:
    with pytest.raises(ValidationError):
        TranscriptIndex(transcript_factory()).search(**kwargs)
