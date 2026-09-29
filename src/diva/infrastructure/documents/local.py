"""Local pypdf, Pillow, ReportLab, Poppler and LibreOffice document adapter."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import zipfile
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from reportlab.pdfgen import canvas

from diva.application.ports.documents import DocumentTransform, DocumentTransformKind
from diva.application.ports.files import ArtifactStore, IncomingContent
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.artifacts import Artifact
from diva.core.documents import DocumentInfo
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.infrastructure.archive import validate_zip_archive


class LocalDocumentProcessor:
    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        *,
        max_pages: int = 500,
        max_inputs: int = 20,
        max_output_bytes: int = 200 * 1024 * 1024,
        max_archive_entries: int = 10_000,
        max_archive_uncompressed_bytes: int = 500 * 1024 * 1024,
        soffice_executable: str = "soffice",
        pdftoppm_executable: str = "pdftoppm",
        chunk_size: int = 64 * 1024,
    ) -> None:
        if (
            min(
                max_pages,
                max_inputs,
                max_output_bytes,
                max_archive_entries,
                max_archive_uncompressed_bytes,
                chunk_size,
            )
            <= 0
        ):
            raise ValueError("document adapter limits must be positive")
        self._store = store
        self._runner = runner
        self._max_pages = max_pages
        self._max_inputs = max_inputs
        self._max_output_bytes = max_output_bytes
        self._max_archive_entries = max_archive_entries
        self._max_archive_uncompressed_bytes = max_archive_uncompressed_bytes
        self._soffice = soffice_executable
        self._pdftoppm = pdftoppm_executable
        self._chunk_size = chunk_size

    async def inspect(self, artifact: Artifact) -> DocumentInfo:
        async with self._store.local_path(artifact) as path:
            return await asyncio.to_thread(self._inspect_path, path, artifact.mime_type)

    def transform(
        self,
        artifacts: tuple[Artifact, ...],
        request: DocumentTransform,
    ) -> _DocumentContentSource:
        if not artifacts or len(artifacts) > self._max_inputs:
            raise LimitExceededError("document adapter input count is invalid")
        return _DocumentContentSource(self, artifacts, request)

    def _inspect_path(self, path: Path, mime_type: str) -> DocumentInfo:
        if mime_type == "application/pdf":
            reader = _pdf_reader(path)
            encrypted = reader.is_encrypted
            if encrypted:
                return DocumentInfo("pdf", None, True)
            pages = len(reader.pages)
            if pages == 0:
                raise UnsupportedInputError("PDF must contain at least one page")
            if pages > self._max_pages:
                raise LimitExceededError("PDF page count exceeds configured limit")
            title = None if reader.metadata is None else reader.metadata.title
            return DocumentInfo("pdf", pages, False, title)
        if mime_type == "text/plain":
            if not path.read_bytes():
                raise UnsupportedInputError("text document must not be empty")
            return DocumentInfo("txt", None, False)
        if mime_type in {
            "application/zip",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }:
            validate_zip_archive(
                path,
                max_entries=self._max_archive_entries,
                max_uncompressed_bytes=self._max_archive_uncompressed_bytes,
                required_entry="word/document.xml",
            )
            return DocumentInfo("docx", None, False)
        raise UnsupportedInputError("unsupported document format")

    async def _render(
        self,
        sources: tuple[Path, ...],
        output_dir: Path,
        request: DocumentTransform,
    ) -> tuple[Path, str]:
        kind = request.kind
        if kind is DocumentTransformKind.PDF_TO_IMAGES:
            output = await self._pdf_to_images(sources[0], output_dir)
            return output, "application/zip"
        if kind is DocumentTransformKind.TO_PDF and zipfile.is_zipfile(sources[0]):
            validate_zip_archive(
                sources[0],
                max_entries=self._max_archive_entries,
                max_uncompressed_bytes=self._max_archive_uncompressed_bytes,
                required_entry="word/document.xml",
            )
            output = await self._office_to_pdf(sources[0], output_dir)
            return output, "application/pdf"
        output, mime_type = await asyncio.to_thread(
            self._render_sync,
            sources,
            output_dir,
            request,
        )
        return output, mime_type

    def _render_sync(
        self,
        sources: tuple[Path, ...],
        output_dir: Path,
        request: DocumentTransform,
    ) -> tuple[Path, str]:
        kind = request.kind
        if kind is DocumentTransformKind.SPLIT_PDF:
            return self._split_pdf(sources[0], output_dir), "application/zip"
        if kind is DocumentTransformKind.IMAGES_TO_PDF:
            return self._images_to_pdf(sources, output_dir), "application/pdf"
        if kind is DocumentTransformKind.TO_PDF:
            return self._text_to_pdf(sources[0], output_dir), "application/pdf"
        if kind is DocumentTransformKind.SIGN_PDF:
            if request.signature is None:
                raise UnsupportedInputError("visual signature is missing")
            return self._sign_pdf(sources[0], output_dir, request.signature), "application/pdf"

        writer = PdfWriter()
        if kind is DocumentTransformKind.MERGE_PDF:
            total = 0
            for source in sources:
                reader = _usable_pdf(source)
                total += len(reader.pages)
                self._require_page_limit(total)
                for page in reader.pages:
                    writer.add_page(page)
        else:
            reader = _usable_pdf(sources[0])
            self._require_page_limit(len(reader.pages))
            selected = _selected_indexes(request, len(reader.pages))
            for index in selected:
                writer.add_page(reader.pages[index])
        output = output_dir / "document.pdf"
        with output.open("wb") as handle:
            writer.write(handle)
        return output, "application/pdf"

    def _split_pdf(self, source: Path, output_dir: Path) -> Path:
        reader = _usable_pdf(source)
        self._require_page_limit(len(reader.pages))
        archive_path = output_dir / "pages.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, page in enumerate(reader.pages, start=1):
                page_path = output_dir / f"page-{index:04d}.pdf"
                writer = PdfWriter()
                writer.add_page(page)
                with page_path.open("wb") as handle:
                    writer.write(handle)
                archive.write(page_path, page_path.name)
        return archive_path

    async def _pdf_to_images(self, source: Path, output_dir: Path) -> Path:
        reader = _usable_pdf(source)
        self._require_page_limit(len(reader.pages))
        prefix = output_dir / "page"
        result = await self._runner.run(
            ProcessRequest(
                (self._pdftoppm, "-png", "-r", "144", str(source), str(prefix)),
                timeout=timedelta(minutes=10),
            )
        )
        images = sorted(output_dir.glob("page-*.png"))
        if result.returncode != 0 or len(images) != len(reader.pages):
            raise UnsupportedInputError("Poppler could not render every PDF page")
        archive_path = output_dir / "pages-images.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for image in images:
                archive.write(image, image.name)
        return archive_path

    def _images_to_pdf(self, sources: tuple[Path, ...], output_dir: Path) -> Path:
        images: list[Image.Image] = []
        try:
            for source in sources:
                opened = Image.open(source)
                if getattr(opened, "n_frames", 1) != 1:
                    raise UnsupportedInputError("animated images cannot be added to PDF")
                images.append(opened.convert("RGB"))
            output = output_dir / "images.pdf"
            images[0].save(output, save_all=True, append_images=images[1:])
            return output
        except (OSError, UnidentifiedImageError) as error:
            raise UnsupportedInputError("image input could not be converted to PDF") from error
        finally:
            for image in images:
                image.close()

    async def _office_to_pdf(self, source: Path, output_dir: Path) -> Path:
        office_input = output_dir / "document.docx"
        await asyncio.to_thread(shutil.copyfile, source, office_input)
        result = await self._runner.run(
            ProcessRequest(
                (
                    self._soffice,
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(output_dir),
                    str(office_input),
                ),
                timeout=timedelta(minutes=5),
            )
        )
        output = output_dir / "document.pdf"
        if result.returncode != 0 or not output.is_file():
            raise UnsupportedInputError("LibreOffice could not convert document")
        _usable_pdf(output)
        return output

    def _text_to_pdf(self, source: Path, output_dir: Path) -> Path:
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise UnsupportedInputError("text document must be valid UTF-8") from error
        if not text:
            raise UnsupportedInputError("text document must not be empty")
        output = output_dir / "text.pdf"
        pdf = canvas.Canvas(str(output))
        text_object = pdf.beginText(40, 800)
        for line in text.splitlines() or [""]:
            text_object.textLine(line[:500])
        pdf.drawText(text_object)
        pdf.save()
        return output

    def _sign_pdf(self, source: Path, output_dir: Path, signature: str) -> Path:
        reader = _usable_pdf(source)
        self._require_page_limit(len(reader.pages))
        writer = PdfWriter(clone_from=source)
        last_page = writer.pages[-1]
        width = float(last_page.mediabox.width)
        height = float(last_page.mediabox.height)
        overlay = output_dir / "signature-overlay.pdf"
        pdf = canvas.Canvas(str(overlay), pagesize=(width, height))
        pdf.setFont("Helvetica", 9)
        pdf.drawRightString(width - 24, 20, signature)
        pdf.save()
        overlay_page = _usable_pdf(overlay).pages[0]
        last_page.merge_page(overlay_page)
        output = output_dir / "signed.pdf"
        with output.open("wb") as handle:
            writer.write(handle)
        return output

    def _require_page_limit(self, pages: int) -> None:
        if pages <= 0:
            raise UnsupportedInputError("PDF must contain at least one page")
        if pages > self._max_pages:
            raise LimitExceededError("PDF page count exceeds configured limit")


class _DocumentContentSource:
    def __init__(
        self,
        processor: LocalDocumentProcessor,
        artifacts: tuple[Artifact, ...],
        request: DocumentTransform,
    ) -> None:
        self._processor = processor
        self._artifacts = artifacts
        self._request = request

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        with tempfile.TemporaryDirectory(prefix="diva-document-") as directory:
            async with AsyncExitStack() as stack:
                source_paths: list[Path] = []
                for artifact in self._artifacts:
                    source_paths.append(
                        await stack.enter_async_context(self._processor._store.local_path(artifact))
                    )
                output, mime_type = await self._processor._render(
                    tuple(source_paths),
                    Path(directory),
                    self._request,
                )
            size = output.stat().st_size if output.is_file() else 0
            if size <= 0:
                raise UnsupportedInputError("document processor produced an empty output")
            if size > self._processor._max_output_bytes:
                raise LimitExceededError("document output exceeds configured byte limit")
            yield IncomingContent(
                output.name,
                mime_type,
                size,
                _file_chunks(output, self._processor._chunk_size),
            )


def _pdf_reader(path: Path) -> PdfReader:
    try:
        return PdfReader(path, strict=True)
    except (OSError, PdfReadError) as error:
        raise UnsupportedInputError("PDF is corrupt or unreadable") from error


def _usable_pdf(path: Path) -> PdfReader:
    reader = _pdf_reader(path)
    if reader.is_encrypted:
        raise UnsupportedInputError("encrypted PDF is not supported")
    if len(reader.pages) == 0:
        raise UnsupportedInputError("PDF must contain at least one page")
    return reader


def _selected_indexes(request: DocumentTransform, page_count: int) -> tuple[int, ...]:
    selected = () if request.selection is None else request.selection.pages
    if request.kind is DocumentTransformKind.EXTRACT_PAGES:
        return tuple(page - 1 for page in selected)
    if request.kind is DocumentTransformKind.REMOVE_PAGES:
        removed = set(selected)
        return tuple(index for index in range(page_count) if index + 1 not in removed)
    if request.kind is DocumentTransformKind.REORDER_PAGES:
        return tuple(page - 1 for page in selected)
    raise UnsupportedInputError("unsupported PDF transform")


async def _file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)
