"""Deterministic transcript exports with shared timecode formatting."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path

# This helper escapes generated output and never parses untrusted XML.
from xml.sax.saxutils import escape  # nosec B406

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib.colors import black
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from diva.core.errors import TemporaryUnavailableError
from diva.core.transcripts import Transcript, TranscriptSegment


class TranscriptExportFormat(StrEnum):
    TXT = "txt"
    DOCX = "docx"
    PDF = "pdf"
    SRT = "srt"
    VTT = "vtt"


@dataclass(frozen=True, slots=True)
class TranscriptExport:
    filename: str
    mime_type: str
    content: bytes


class TranscriptExporter:
    def __init__(self, *, pdf_font_path: Path | None = None) -> None:
        self._pdf_font_path = pdf_font_path

    def render(self, transcript: Transcript, output: TranscriptExportFormat) -> TranscriptExport:
        stem = f"transcript-{transcript.id}"
        if output is TranscriptExportFormat.TXT:
            return TranscriptExport(f"{stem}.txt", "text/plain", _txt(transcript).encode())
        if output is TranscriptExportFormat.SRT:
            return TranscriptExport(
                f"{stem}.srt", "application/x-subrip", _srt(transcript).encode()
            )
        if output is TranscriptExportFormat.VTT:
            return TranscriptExport(f"{stem}.vtt", "text/vtt", _vtt(transcript).encode())
        if output is TranscriptExportFormat.DOCX:
            return TranscriptExport(
                f"{stem}.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                _docx(transcript),
            )
        return TranscriptExport(
            f"{stem}.pdf",
            "application/pdf",
            _pdf(transcript, self._pdf_font_path),
        )


def _label(segment: TranscriptSegment) -> str:
    timestamp = _timecode(segment.start_ms, separator=".")
    return f"{timestamp}  {segment.speaker}" if segment.speaker else timestamp


def _txt(transcript: Transcript) -> str:
    return "".join(f"[{_label(segment)}] {segment.text}\n" for segment in transcript.segments)


def _srt(transcript: Transcript) -> str:
    return "".join(
        f"{segment.index + 1}\n{_timecode(segment.start_ms)} --> {_timecode(segment.end_ms)}\n"
        f"{segment.text}\n\n"
        for segment in transcript.segments
    )


def _vtt(transcript: Transcript) -> str:
    body = "".join(
        f"{_timecode(segment.start_ms, separator='.')} --> "
        f"{_timecode(segment.end_ms, separator='.')}\n{segment.text}\n\n"
        for segment in transcript.segments
    )
    return f"WEBVTT\n\n{body}"


def _timecode(value_ms: int, *, separator: str = ",") -> str:
    hours, remainder = divmod(value_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{milliseconds:03d}"


def _docx(transcript: Transcript) -> bytes:
    document = Document()
    section = document.sections[0]
    section.start_type = WD_SECTION_START.NEW_PAGE
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(0.9)
    styles = document.styles
    styles["Normal"].font.name = "Arial"
    styles["Normal"].font.size = Pt(11)
    title_style = styles["Title"]
    title_style.font.name = "Arial"
    title_style.font.color.rgb = RGBColor(0, 0, 0)
    title_style.font.size = Pt(28)
    title_style.font.bold = True
    title_properties = title_style._element.get_or_add_pPr()
    for existing_border in title_properties.findall(qn("w:pBdr")):
        title_properties.remove(existing_border)
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "nil")
    borders.append(bottom)
    title_properties.append(borders)
    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_run = title.add_run("Transcript")
    title_run.font.color.rgb = RGBColor(0, 0, 0)
    duration = _timecode(transcript.duration_ms, separator=".")
    intro = document.add_paragraph(f"Language {transcript.language}  Duration {duration}")
    intro.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for segment in transcript.segments:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(8)
        label = paragraph.add_run(f"{_label(segment)}\n")
        label.bold = True
        paragraph.add_run(segment.text)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def _pdf(transcript: Transcript, configured_font: Path | None) -> bytes:
    font_path = configured_font or _find_pdf_font()
    if font_path is None or not font_path.is_file():
        raise TemporaryUnavailableError("Unicode PDF font is unavailable")
    font_name = "DivaTranscriptUnicode"
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
    stream = BytesIO()
    document = SimpleDocTemplate(
        stream,
        pagesize=LETTER,
        leftMargin=0.9 * inch,
        rightMargin=0.9 * inch,
        topMargin=0.8 * inch,
        bottomMargin=0.8 * inch,
        title="Transcript",
    )
    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "TranscriptTitle",
        parent=styles["Title"],
        fontName=font_name,
        textColor=black,
        alignment=TA_CENTER,
    )
    body = ParagraphStyle(
        "TranscriptBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=11,
        leading=15,
        spaceAfter=8,
    )
    story = [Paragraph("Transcript", title), Spacer(1, 12)]
    for segment in transcript.segments:
        label = escape(_label(segment))
        segment_text = escape(segment.text)
        story.append(Paragraph(f"<b>{label}</b><br/>{segment_text}", body))
    document.build(story)
    return stream.getvalue()


def _find_pdf_font() -> Path | None:
    candidates = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
    )
    return next((path for path in candidates if path.is_file()), None)
