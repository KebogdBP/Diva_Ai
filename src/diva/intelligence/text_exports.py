"""Deterministic exports for saved subtitles and comment threads."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape  # nosec B406

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from reportlab.lib.colors import black
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from diva.core.errors import TemporaryUnavailableError, ValidationError


class TextExportFormat(StrEnum):
    TXT = "txt"
    MARKDOWN = "md"
    DOCX = "docx"
    PDF = "pdf"


@dataclass(frozen=True, slots=True)
class TextExport:
    filename: str
    mime_type: str
    content: bytes


class TextDocumentExporter:
    def __init__(self, *, pdf_font_path: Path | None = None) -> None:
        self._pdf_font_path = pdf_font_path

    def render(
        self,
        text: str,
        output: TextExportFormat,
        *,
        title: str,
        stem: str,
    ) -> TextExport:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            raise ValidationError("text export cannot be empty")
        safe_stem = stem.strip().strip(".") or "diva-text"
        if output is TextExportFormat.TXT:
            return TextExport(f"{safe_stem}.txt", "text/plain", (normalized + "\n").encode())
        if output is TextExportFormat.MARKDOWN:
            markdown = f"# {title.strip() or 'Diva'}\n\n{normalized}\n"
            return TextExport(f"{safe_stem}.md", "text/plain", markdown.encode())
        if output is TextExportFormat.DOCX:
            return TextExport(
                f"{safe_stem}.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                _docx(normalized, title),
            )
        return TextExport(
            f"{safe_stem}.pdf",
            "application/pdf",
            _pdf(normalized, title, self._pdf_font_path),
        )


def _docx(text: str, title: str) -> bytes:
    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(11)
    heading = document.add_heading(title.strip() or "Diva", level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for block in text.split("\n\n"):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(8)
        for index, line in enumerate(block.splitlines()):
            if index:
                paragraph.add_run().add_break()
            paragraph.add_run(line)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def _pdf(text: str, title: str, configured_font: Path | None) -> bytes:
    font_path = configured_font or _find_pdf_font()
    if font_path is None or not font_path.is_file():
        raise TemporaryUnavailableError("Unicode PDF font is unavailable")
    font_name = "DivaTextUnicode"
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
    stream = BytesIO()
    document = SimpleDocTemplate(
        stream,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DivaTextTitle",
        parent=styles["Title"],
        fontName=font_name,
        textColor=black,
        alignment=TA_CENTER,
    )
    body = ParagraphStyle(
        "DivaTextBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=10.5,
        leading=14,
        spaceAfter=8,
    )
    story = [Paragraph(escape(title.strip() or "Diva"), title_style), Spacer(1, 10)]
    for block in text.split("\n\n"):
        rendered = "<br/>".join(escape(line) for line in block.splitlines())
        story.append(Paragraph(rendered or " ", body))
    document.build(story)
    return stream.getvalue()


def _find_pdf_font() -> Path | None:
    candidates = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
    )
    return next((path for path in candidates if path.is_file()), None)
