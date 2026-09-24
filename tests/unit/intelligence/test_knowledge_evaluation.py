from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.intelligence.knowledge import PROMPT_VERSION
from diva.intelligence.retrieval import TranscriptIndex

DATASET = Path(__file__).parents[2] / "fixtures" / "knowledge" / "evaluation-v1.json"


def test_versioned_retrieval_evaluation_has_perfect_top_hit_precision_and_recall() -> None:
    dataset = json.loads(DATASET.read_text())
    assert dataset["version"] == PROMPT_VERSION
    true_positives = false_positives = false_negatives = 0

    for case_number, case in enumerate(dataset["cases"], start=1):
        transcript = _transcript(case_number, case["language"], tuple(case["segments"]))
        actual = TranscriptIndex(transcript).search(case["question"], limit=1)
        actual_indexes = {hit.segment.index for hit in actual}
        expected_indexes = set(case["expected_segment_indexes"])
        true_positives += len(actual_indexes & expected_indexes)
        false_positives += len(actual_indexes - expected_indexes)
        false_negatives += len(expected_indexes - actual_indexes)

    precision = true_positives / (true_positives + false_positives)
    recall = true_positives / (true_positives + false_negatives)
    assert precision == 1.0
    assert recall == 1.0


def _transcript(case_number: int, language: str, texts: tuple[str, ...]) -> Transcript:
    segments = tuple(
        TranscriptSegment(
            SegmentId(UUID(f"40000000-0000-4000-8000-{case_number * 100 + index:012d}")),
            index,
            index * 1_000,
            (index + 1) * 1_000,
            text,
        )
        for index, text in enumerate(texts)
    )
    return Transcript(
        TranscriptId(UUID(f"50000000-0000-4000-8000-{case_number:012d}")),
        OperationId(UUID(f"10000000-0000-4000-8000-{case_number:012d}")),
        ArtifactId(UUID(f"20000000-0000-4000-8000-{case_number:012d}")),
        UserId(42),
        "a" * 64,
        f"{case_number:x}" * 64,
        TranscriptSource.PROVIDER,
        language,
        "fixture",
        "fixture",
        len(segments) * 1_000,
        len(segments) * 1_000,
        0,
        datetime(2026, 9, 24, tzinfo=UTC),
        segments,
    )
