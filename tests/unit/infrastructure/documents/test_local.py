from __future__ import annotations

import asyncio
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from diva.application.ports.documents import DocumentTransform, DocumentTransformKind
from diva.application.ports.processes import ProcessResult
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.documents import PageSelection
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.documents.local import LocalDocumentProcessor


class Store:
    def __init__(self, paths: dict[ArtifactId, Path]) -> None:
        self.paths = paths

    @asynccontextmanager
    async def local_path(self, artifact):
        yield self.paths[artifact.id]


class Runner:
    def __init__(self) -> None:
        self.requests = []

    async def run(self, request):
        self.requests.append(request)
        if request.argv[0] == "pdftoppm":
            source = Path(request.argv[-2])
            prefix = Path(request.argv[-1])
            for index in range(len(PdfReader(source).pages)):
                Image.new("RGB", (20, 20), "white").save(
                    prefix.parent / f"{prefix.name}-{index + 1}.png"
                )
        elif request.argv[0] == "soffice":
            output_dir = Path(request.argv[request.argv.index("--outdir") + 1])
            _pdf(output_dir / "document.pdf", ("DOCX",))
        return ProcessResult(request.argv, 0, b"", b"")


def item(path: Path, suffix: int, mime_type: str, kind: ArtifactKind) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID(f"20000000-0000-4000-8000-{suffix:012d}")),
        OperationId(UUID(f"10000000-0000-4000-8000-{suffix:012d}")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        f"workspaces/42/{suffix}/artifacts/input",
        path.name,
        mime_type,
        path.stat().st_size,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


def _pdf(path: Path, labels: tuple[str, ...]) -> None:
    document = canvas.Canvas(str(path))
    for label in labels:
        document.drawString(72, 720, label)
        document.showPage()
    document.save()


async def render(processor, artifacts, request) -> tuple[str, bytes]:
    source = processor.transform(artifacts, request)
    async with source.open() as incoming:
        return incoming.filename, b"".join([chunk async for chunk in incoming.chunks])


def test_pdf_inspect_merge_select_split_and_visual_signature(tmp_path: Path) -> None:
    first_path = tmp_path / "first.pdf"
    second_path = tmp_path / "second.pdf"
    _pdf(first_path, ("ONE", "TWO", "THREE"))
    _pdf(second_path, ("FOUR",))
    first = item(first_path, 1, "application/pdf", ArtifactKind.DOCUMENT)
    second = item(second_path, 2, "application/pdf", ArtifactKind.DOCUMENT)
    processor = LocalDocumentProcessor(
        Store({first.id: first_path, second.id: second_path}),  # type: ignore[arg-type]
        Runner(),
    )

    info = asyncio.run(processor.inspect(first))
    _, merged = asyncio.run(
        render(processor, (first, second), DocumentTransform(DocumentTransformKind.MERGE_PDF))
    )
    _, extracted = asyncio.run(
        render(
            processor,
            (first,),
            DocumentTransform(DocumentTransformKind.EXTRACT_PAGES, PageSelection((3, 1))),
        )
    )
    _, removed = asyncio.run(
        render(
            processor,
            (first,),
            DocumentTransform(DocumentTransformKind.REMOVE_PAGES, PageSelection((2,))),
        )
    )
    _, reordered = asyncio.run(
        render(
            processor,
            (first,),
            DocumentTransform(DocumentTransformKind.REORDER_PAGES, PageSelection((2, 3, 1))),
        )
    )
    split_name, split = asyncio.run(
        render(processor, (first,), DocumentTransform(DocumentTransformKind.SPLIT_PDF))
    )
    _, signed = asyncio.run(
        render(
            processor,
            (first,),
            DocumentTransform(DocumentTransformKind.SIGN_PDF, signature="Approved by Diva_Ai"),
        )
    )

    assert info.page_count == 3 and not info.encrypted
    assert len(PdfReader(BytesIO(merged)).pages) == 4
    extracted_reader = PdfReader(BytesIO(extracted))
    assert [page.extract_text().strip() for page in extracted_reader.pages] == ["THREE", "ONE"]
    assert [page.extract_text().strip() for page in PdfReader(BytesIO(removed)).pages] == [
        "ONE",
        "THREE",
    ]
    assert [page.extract_text().strip() for page in PdfReader(BytesIO(reordered)).pages] == [
        "TWO",
        "THREE",
        "ONE",
    ]
    assert split_name == "pages.zip"
    with zipfile.ZipFile(BytesIO(split)) as archive:
        assert archive.namelist() == ["page-0001.pdf", "page-0002.pdf", "page-0003.pdf"]
    assert "Approved by Diva_Ai" in PdfReader(BytesIO(signed)).pages[-1].extract_text()


def test_pdf_to_images_images_to_pdf_and_text_to_pdf(tmp_path: Path) -> None:
    pdf_path = tmp_path / "source.pdf"
    image_path = tmp_path / "image.png"
    text_path = tmp_path / "notes.txt"
    _pdf(pdf_path, ("ONE", "TWO"))
    Image.new("RGBA", (10, 20), (255, 0, 0, 100)).save(image_path)
    text_path.write_text("Hello document")
    pdf = item(pdf_path, 1, "application/pdf", ArtifactKind.DOCUMENT)
    image = item(image_path, 2, "image/png", ArtifactKind.IMAGE)
    text = item(text_path, 3, "text/plain", ArtifactKind.TEXT)
    runner = Runner()
    processor = LocalDocumentProcessor(
        Store({pdf.id: pdf_path, image.id: image_path, text.id: text_path}), runner
    )  # type: ignore[arg-type]

    _, pages_zip = asyncio.run(
        render(processor, (pdf,), DocumentTransform(DocumentTransformKind.PDF_TO_IMAGES))
    )
    _, images_pdf = asyncio.run(
        render(processor, (image,), DocumentTransform(DocumentTransformKind.IMAGES_TO_PDF))
    )
    _, text_pdf = asyncio.run(
        render(processor, (text,), DocumentTransform(DocumentTransformKind.TO_PDF))
    )

    with zipfile.ZipFile(BytesIO(pages_zip)) as archive:
        assert archive.namelist() == ["page-1.png", "page-2.png"]
    assert len(PdfReader(BytesIO(images_pdf)).pages) == 1
    assert "Hello document" in PdfReader(BytesIO(text_pdf)).pages[0].extract_text()
    assert runner.requests[0].argv[0] == "pdftoppm"


def test_docx_validation_and_conversion_use_bounded_libreoffice_command(
    tmp_path: Path,
) -> None:
    docx_path = tmp_path / "input.docx"
    with zipfile.ZipFile(docx_path, "w") as archive:
        archive.writestr("word/document.xml", "<document/>")
    docx = item(docx_path, 1, "application/zip", ArtifactKind.DOCUMENT)
    runner = Runner()
    processor = LocalDocumentProcessor(Store({docx.id: docx_path}), runner)  # type: ignore[arg-type]

    info = asyncio.run(processor.inspect(docx))
    _, output = asyncio.run(
        render(processor, (docx,), DocumentTransform(DocumentTransformKind.TO_PDF))
    )

    assert info.format == "docx"
    assert len(PdfReader(BytesIO(output)).pages) == 1
    request = runner.requests[0]
    assert request.argv[0] == "soffice"
    assert request.timeout == timedelta(minutes=5)


def test_inspect_rejects_empty_text_bad_docx_and_unknown_format(tmp_path: Path) -> None:
    empty_text_path = tmp_path / "empty.txt"
    empty_text_path.write_bytes(b"")
    bad_docx_path = tmp_path / "bad.docx"
    with zipfile.ZipFile(bad_docx_path, "w") as archive:
        archive.writestr("other.xml", "<other/>")
    binary_path = tmp_path / "binary.bin"
    binary_path.write_bytes(b"data")
    text_path = tmp_path / "text.txt"
    text_path.write_text("content")
    corrupt_docx_path = tmp_path / "corrupt.docx"
    corrupt_docx_path.write_bytes(b"not zip")
    empty_text = item(empty_text_path, 1, "text/plain", ArtifactKind.TEXT)
    bad_docx = item(bad_docx_path, 2, "application/zip", ArtifactKind.DOCUMENT)
    binary = item(binary_path, 3, "application/octet-stream", ArtifactKind.DOCUMENT)
    text = item(text_path, 4, "text/plain", ArtifactKind.TEXT)
    corrupt_docx = item(corrupt_docx_path, 5, "application/zip", ArtifactKind.DOCUMENT)
    processor = LocalDocumentProcessor(
        Store(
            {
                empty_text.id: empty_text_path,
                bad_docx.id: bad_docx_path,
                binary.id: binary_path,
                text.id: text_path,
                corrupt_docx.id: corrupt_docx_path,
            }
        ),  # type: ignore[arg-type]
        Runner(),
    )

    with pytest.raises(UnsupportedInputError, match="empty"):
        asyncio.run(processor.inspect(empty_text))
    with pytest.raises(UnsupportedInputError, match="document body"):
        asyncio.run(processor.inspect(bad_docx))
    with pytest.raises(UnsupportedInputError, match="format"):
        asyncio.run(processor.inspect(binary))
    assert asyncio.run(processor.inspect(text)).format == "txt"
    with pytest.raises(UnsupportedInputError, match="corrupt"):
        asyncio.run(processor.inspect(corrupt_docx))


def test_adapter_validates_limits_inputs_and_invalid_text(tmp_path: Path) -> None:
    text_path = tmp_path / "invalid.txt"
    text_path.write_bytes(b"\xff")
    text = item(text_path, 1, "text/plain", ArtifactKind.TEXT)
    processor = LocalDocumentProcessor(Store({text.id: text_path}), Runner())  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="limits"):
        LocalDocumentProcessor(Store({}), Runner(), max_pages=0)  # type: ignore[arg-type]
    with pytest.raises(LimitExceededError, match="input count"):
        processor.transform((), DocumentTransform(DocumentTransformKind.TO_PDF))
    with pytest.raises(UnsupportedInputError, match="UTF-8"):
        asyncio.run(render(processor, (text,), DocumentTransform(DocumentTransformKind.TO_PDF)))


def test_corrupt_empty_encrypted_large_and_oversize_documents_are_rejected(
    tmp_path: Path,
) -> None:
    corrupt_path = tmp_path / "corrupt.pdf"
    corrupt_path.write_bytes(b"not a pdf")
    corrupt = item(corrupt_path, 1, "application/pdf", ArtifactKind.DOCUMENT)
    processor = LocalDocumentProcessor(Store({corrupt.id: corrupt_path}), Runner())  # type: ignore[arg-type]
    with pytest.raises(UnsupportedInputError, match="corrupt"):
        asyncio.run(processor.inspect(corrupt))

    empty_path = tmp_path / "empty.pdf"
    PdfWriter().write(empty_path)
    empty = item(empty_path, 2, "application/pdf", ArtifactKind.DOCUMENT)
    with pytest.raises(UnsupportedInputError, match="one page"):
        asyncio.run(
            LocalDocumentProcessor(Store({empty.id: empty_path}), Runner()).inspect(empty)  # type: ignore[arg-type]
        )

    encrypted_path = tmp_path / "encrypted.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("secret")
    writer.write(encrypted_path)
    encrypted = item(encrypted_path, 3, "application/pdf", ArtifactKind.DOCUMENT)
    encrypted_processor = LocalDocumentProcessor(Store({encrypted.id: encrypted_path}), Runner())  # type: ignore[arg-type]
    assert asyncio.run(encrypted_processor.inspect(encrypted)).encrypted
    with pytest.raises(UnsupportedInputError, match="encrypted"):
        asyncio.run(
            render(
                encrypted_processor,
                (encrypted,),
                DocumentTransform(DocumentTransformKind.SPLIT_PDF),
            )
        )

    large_path = tmp_path / "large.pdf"
    _pdf(large_path, ("ONE", "TWO"))
    large = item(large_path, 4, "application/pdf", ArtifactKind.DOCUMENT)
    with pytest.raises(LimitExceededError, match="page"):
        asyncio.run(
            LocalDocumentProcessor(Store({large.id: large_path}), Runner(), max_pages=1).inspect(
                large
            )  # type: ignore[arg-type]
        )
    with pytest.raises(LimitExceededError, match="output"):
        asyncio.run(
            render(
                LocalDocumentProcessor(Store({large.id: large_path}), Runner(), max_output_bytes=1),  # type: ignore[arg-type]
                (large,),
                DocumentTransform(DocumentTransformKind.SPLIT_PDF),
            )
        )
