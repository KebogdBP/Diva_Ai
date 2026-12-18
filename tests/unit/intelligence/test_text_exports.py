# ruff: noqa: RUF001
from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from pypdf import PdfReader

from diva.core.errors import ValidationError
from diva.intelligence.text_exports import TextDocumentExporter, TextExportFormat


def _font() -> Path:
    candidates = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
    )
    return next(item for item in candidates if item.is_file())


def test_text_exports_preserve_unicode_in_common_formats() -> None:
    exporter = TextDocumentExporter(pdf_font_path=_font())
    text = "Анна 👍 12\nОтличное видео! 🔥\n\nБорис\nПолезный комментарий."

    plain = exporter.render(text, TextExportFormat.TXT, title="Комментарии", stem="comments-ru")
    markdown = exporter.render(
        text,
        TextExportFormat.MARKDOWN,
        title="Комментарии",
        stem="comments-ru",
    )
    docx = exporter.render(text, TextExportFormat.DOCX, title="Комментарии", stem="comments-ru")
    pdf = exporter.render(text, TextExportFormat.PDF, title="Комментарии", stem="comments-ru")

    assert plain.filename == "comments-ru.txt" and "Анна" in plain.content.decode()
    assert markdown.filename == "comments-ru.md"
    assert markdown.content.decode().startswith("# Комментарии")
    document = Document(BytesIO(docx.content))
    assert any("Отличное видео" in paragraph.text for paragraph in document.paragraphs)
    assert pdf.content.startswith(b"%PDF-")
    assert len(PdfReader(BytesIO(pdf.content)).pages) == 1


def test_text_export_rejects_empty_content_and_normalizes_empty_stem() -> None:
    exporter = TextDocumentExporter(pdf_font_path=_font())
    with pytest.raises(ValidationError, match="empty"):
        exporter.render(" \n", TextExportFormat.TXT, title="", stem="")
    exported = exporter.render("Diva", TextExportFormat.TXT, title="", stem="...")
    assert exported.filename == "diva-text.txt"
