from __future__ import annotations

from diva.intelligence.knowledge_exports import render_answer, render_chapters, render_summary
from diva.intelligence.language import (
    Chapter,
    ChapterResult,
    GroundedAnswer,
    ModelUsage,
    SummaryResult,
    SummaryStyle,
)


def test_knowledge_exports_include_exact_segment_references_and_timecodes(
    transcript_factory,
) -> None:
    transcript = transcript_factory(texts=("alpha", "beta"))
    first, second = (segment.id for segment in transcript.segments)
    usage = ModelUsage(10, 5, 3, 1)

    summary = render_summary(
        SummaryResult(
            transcript.id,
            SummaryStyle.STUDY,
            "Study notes",
            (second,),
            "provider",
            "model",
            "v1",
            usage,
        ),
        transcript,
    ).decode()
    chapters = render_chapters(
        ChapterResult(
            transcript.id,
            (Chapter("Intro", "Overview", 0, 2_000, (first, second)),),
            "provider",
            "model",
            "v1",
            usage,
        ),
        transcript,
    ).decode()
    answer = render_answer(
        GroundedAnswer(
            transcript.id,
            "Question?",
            True,
            "Answer.",
            (first,),
            "provider",
            "model",
            "v1",
            usage,
        ),
        transcript,
    ).decode()

    assert "[00:00:01]" in summary
    assert str(second) not in summary
    assert "00:00:00-00:00:02 Intro" in chapters
    assert "Фрагменты: [00:00:00], [00:00:01]" in chapters
    assert str(first) not in chapters
    assert "⏱ Фрагменты\n[00:00:00]" in answer
    assert str(first) not in answer


def test_refusal_export_has_no_fabricated_sources(transcript_factory) -> None:
    transcript = transcript_factory()
    result = GroundedAnswer(
        transcript.id,
        "Unknown?",
        False,
        "No information.",
        (),
        None,
        None,
        "v1",
        ModelUsage.empty(),
    )

    rendered = render_answer(result, transcript).decode()

    assert "No information." in rendered
    assert "Sources" not in rendered
