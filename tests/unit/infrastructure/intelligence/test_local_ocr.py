from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from docx import Document
from reportlab.pdfgen.canvas import Canvas

from diva.application.ports.processes import ProcessResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.intelligence.local_ocr import LocalOCRProvider

NOW = datetime(2026, 9, 24, 18, tzinfo=UTC)


def artifact(path: Path, mime_type: str) -> Artifact:
    kind = ArtifactKind.IMAGE if mime_type.startswith("image/") else ArtifactKind.DOCUMENT
    return Artifact(
        ArtifactId(UUID("10000000-0000-4000-8000-000000000001")),
        OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        "workspaces/42/op/artifacts/input",
        path.name,
        mime_type,
        path.stat().st_size,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def local_path(self, item):
        yield self.path

    async def read_chunks(self, item, *, chunk_size: int = 64 * 1024) -> AsyncIterator[bytes]:
        yield self.path.read_bytes()


class Runner:
    def __init__(self, stdout: bytes = b"Recognized text", returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.calls = []

    async def run(self, request):
        self.calls.append(request)
        return ProcessResult(request.argv, self.returncode, self.stdout, b"")


def test_local_ocr_reads_utf8_text_with_character_limit(tmp_path: Path) -> None:
    source = tmp_path / "input.txt"
    source.write_text("Привет, OCR", encoding="utf-8")
    result = asyncio.run(
        LocalOCRProvider(Store(source), Runner(), max_characters=100).recognize(
            artifact(source, "text/plain")
        )
    )

    assert result.pages[0].text == "Привет, OCR"
    assert result.model == "utf8" and result.cost_microunits == 0

    with pytest.raises(LimitExceededError):
        asyncio.run(
            LocalOCRProvider(Store(source), Runner(), max_characters=2).recognize(
                artifact(source, "text/plain")
            )
        )


def test_local_ocr_extracts_real_pdf_and_docx_without_external_call(tmp_path: Path) -> None:
    pdf = tmp_path / "input.pdf"
    canvas = Canvas(str(pdf))
    canvas.drawString(72, 720, "Invoice number 42")
    canvas.save()
    runner = Runner()
    pdf_result = asyncio.run(
        LocalOCRProvider(Store(pdf), runner).recognize(artifact(pdf, "application/pdf"))
    )

    docx = tmp_path / "input.docx"
    document = Document()
    document.add_paragraph("Contract value 100")
    document.save(docx)
    docx_result = asyncio.run(
        LocalOCRProvider(Store(docx), runner).recognize(
            artifact(
                docx,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        )
    )

    assert "Invoice number 42" in pdf_result.pages[0].text
    assert docx_result.pages[0].text == "Contract value 100"
    assert runner.calls == []


def test_local_ocr_uses_bounded_tesseract_for_image(tmp_path: Path) -> None:
    source = tmp_path / "input.png"
    source.write_bytes(b"not-decoded-by-adapter")
    runner = Runner(b"Scanned value 77\n")

    result = asyncio.run(
        LocalOCRProvider(Store(source), runner).recognize(artifact(source, "image/png"))
    )

    assert result.pages[0].text == "Scanned value 77"
    assert runner.calls[0].argv[:3] == ("tesseract", str(source), "stdout")
    assert runner.calls[0].timeout == timedelta(minutes=2)


def test_local_ocr_rejects_failed_empty_and_unsupported_inputs(tmp_path: Path) -> None:
    image = tmp_path / "input.png"
    image.write_bytes(b"x")
    with pytest.raises(UnsupportedInputError, match="tesseract"):
        asyncio.run(
            LocalOCRProvider(Store(image), Runner(returncode=1)).recognize(
                artifact(image, "image/png")
            )
        )
    with pytest.raises(UnsupportedInputError, match="no readable text"):
        asyncio.run(
            LocalOCRProvider(Store(image), Runner(b"  ")).recognize(artifact(image, "image/png"))
        )
    with pytest.raises(UnsupportedInputError, match="does not support"):
        asyncio.run(
            LocalOCRProvider(Store(image), Runner()).recognize(
                artifact(image, "application/octet-stream")
            )
        )
