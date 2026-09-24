from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import pytest

from diva.core.errors import TemporaryUnavailableError
from diva.core.identifiers import ArtifactId, OperationId, SegmentId, TranscriptId, UserId
from diva.core.transcripts import Transcript, TranscriptSegment, TranscriptSource
from diva.intelligence.exports import TranscriptExporter, TranscriptExportFormat

NOW = datetime(2026, 9, 24, 13, tzinfo=UTC)


def transcript() -> Transcript:
    return Transcript(
        TranscriptId(UUID("50000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        UserId(42),
        "a" * 64,
        "b" * 64,
        TranscriptSource.PROVIDER,
        "ru",
        "fake",
        "model",
        90_062_003,
        1_000,
        1,
        NOW,
        (
            TranscriptSegment(
                SegmentId(UUID("40000000-0000-4000-8000-000000000001")),
                0,
                3_723_004,
                3_724_005,
                "Привет, мир",
                "SPEAKER_00",
                0.9,
            ),
            TranscriptSegment(
                SegmentId(UUID("40000000-0000-4000-8000-000000000002")),
                1,
                90_061_001,
                90_062_002,
                "Second segment",
            ),
        ),
    )


def test_text_and_subtitle_exports_have_exact_timecodes() -> None:
    exporter = TranscriptExporter()
    txt = exporter.render(transcript(), TranscriptExportFormat.TXT)
    srt = exporter.render(transcript(), TranscriptExportFormat.SRT)
    vtt = exporter.render(transcript(), TranscriptExportFormat.VTT)
    assert txt.mime_type == "text/plain"
    assert "[01:02:03.004  SPEAKER_00]" in txt.content.decode()
    assert "1\n01:02:03,004 --> 01:02:04,005\n" in srt.content.decode()
    assert "25:01:01.001 --> 25:01:02.002" in vtt.content.decode()
    assert vtt.content.startswith(b"WEBVTT\n\n")


def test_docx_is_valid_ooxml_with_title_and_unicode_text() -> None:
    exported = TranscriptExporter().render(transcript(), TranscriptExportFormat.DOCX)
    assert exported.filename.endswith(".docx")
    with ZipFile(BytesIO(exported.content)) as archive:
        document_xml = archive.read("word/document.xml").decode()
        settings_xml = archive.read("word/settings.xml")
    assert "Transcript" in document_xml
    assert "Привет, мир" in document_xml
    assert settings_xml


def test_pdf_is_nonempty_and_contains_a_page() -> None:
    exporter = TranscriptExporter()
    exported = exporter.render(transcript(), TranscriptExportFormat.PDF)
    repeated = exporter.render(transcript(), TranscriptExportFormat.PDF)
    assert exported.filename.endswith(".pdf")
    assert exported.content.startswith(b"%PDF-")
    assert len(exported.content) > 1_000
    assert b"/Type /Page" in exported.content
    assert repeated.content.startswith(b"%PDF-")


def test_pdf_requires_available_unicode_font(tmp_path: Path) -> None:
    with pytest.raises(TemporaryUnavailableError):
        TranscriptExporter(pdf_font_path=tmp_path / "missing.ttf").render(
            transcript(), TranscriptExportFormat.PDF
        )


def test_pdf_escapes_user_supplied_markup() -> None:
    source = transcript()
    malicious = Transcript(
        source.id,
        source.operation_id,
        source.input_artifact_id,
        source.owner_user_id,
        source.input_checksum,
        source.cache_key,
        source.source,
        source.language,
        source.provider,
        source.model,
        source.duration_ms,
        source.billed_duration_ms,
        source.cost_microunits,
        source.created_at,
        (
            TranscriptSegment(
                source.segments[0].id,
                0,
                0,
                1_000,
                "5 < 7 & <font color='red'>safe</font>",
            ),
        ),
    )

    exported = TranscriptExporter().render(malicious, TranscriptExportFormat.PDF)

    assert exported.content.startswith(b"%PDF-")
