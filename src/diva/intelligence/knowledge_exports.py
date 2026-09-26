"""Plain-text presentation of grounded knowledge results."""

from __future__ import annotations

from collections.abc import Mapping

from diva.core.identifiers import SegmentId
from diva.core.transcripts import Transcript, TranscriptSegment
from diva.intelligence.language import ChapterResult, GroundedAnswer, SummaryResult


def render_summary(result: SummaryResult, transcript: Transcript) -> bytes:
    references = _references(result.citations, transcript)
    return (f"📝 Краткое содержание\n\n{result.text}\n\n⏱ Фрагменты\n{references}\n").encode()


def render_chapters(result: ChapterResult, transcript: Transcript) -> bytes:
    lines = ["🧭 Главы и таймкоды", ""]
    for index, chapter in enumerate(result.chapters, start=1):
        lines.extend(
            (
                f"{index}. {_timecode(chapter.start_ms)}-{_timecode(chapter.end_ms)} "
                f"{chapter.title}",
                chapter.summary,
                f"Фрагменты: {_references(chapter.citations, transcript, separator=', ')}",
                "",
            )
        )
    return "\n".join(lines).encode()


def render_answer(result: GroundedAnswer, transcript: Transcript) -> bytes:
    sources = (
        f"\n\n⏱ Фрагменты\n{_references(result.citations, transcript)}" if result.citations else ""
    )
    return (
        f"❓ Ваш вопрос\n{result.question}\n\n💜 Мой ответ\n{result.answer}{sources}\n\n"
        "Можете задать следующий вопрос — я сохраняю контекст этого материала 30 минут.\n"
    ).encode()


def _references(
    citations: tuple[SegmentId, ...],
    transcript: Transcript,
    *,
    separator: str = "\n",
) -> str:
    segments: Mapping[SegmentId, TranscriptSegment] = {
        segment.id: segment for segment in transcript.segments
    }
    return separator.join(f"[{_timecode(segments[citation].start_ms)}]" for citation in citations)


def _timecode(value_ms: int) -> str:
    hours, remainder = divmod(value_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds = remainder // 1_000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
