"""Bounded local text extraction and OCR behind the document AI contract."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from diva.application.ports.files import ArtifactStore
from diva.application.ports.processes import ProcessRequest, ProcessRunner
from diva.core.artifacts import Artifact
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.infrastructure.archive import validate_zip_archive
from diva.intelligence.document_ai import OCRPage, OCRResult

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})


class LocalOCRProvider:
    provider_id = "local-ocr"

    def __init__(
        self,
        store: ArtifactStore,
        runner: ProcessRunner,
        *,
        max_pages: int = 50,
        max_characters: int = 500_000,
        timeout: timedelta = timedelta(minutes=2),
        languages: str = "eng+rus",
        max_archive_entries: int = 10_000,
        max_archive_uncompressed_bytes: int = 500 * 1024 * 1024,
    ) -> None:
        if min(
            max_pages, max_characters, max_archive_entries, max_archive_uncompressed_bytes
        ) <= 0 or timeout <= timedelta(0):
            raise ValueError("local OCR limits must be positive")
        if not languages.strip() or any(character.isspace() for character in languages):
            raise ValueError("OCR languages must be a non-empty tesseract language expression")
        self._store = store
        self._runner = runner
        self._max_pages = max_pages
        self._max_characters = max_characters
        self._timeout = timeout
        self._languages = languages
        self._max_archive_entries = max_archive_entries
        self._max_archive_uncompressed_bytes = max_archive_uncompressed_bytes

    async def recognize(self, artifact: Artifact) -> OCRResult:
        if artifact.mime_type == "text/plain":
            text = await self._read_text(artifact)
            return self._result((text,), model="utf8")
        async with self._store.local_path(artifact) as path:
            if artifact.mime_type == "application/pdf":
                texts = await asyncio.to_thread(self._pdf_text, path)
                if any(text.strip() for text in texts):
                    return self._result(texts, model="pypdf-6")
                texts = await self._ocr_pdf(path)
                return self._result(texts, model="pdftoppm+tesseract-5")
            if artifact.mime_type == _DOCX_MIME or (
                artifact.mime_type == "application/zip"
                and artifact.filename.lower().endswith(".docx")
            ):
                text = await asyncio.to_thread(self._docx_text, path)
                return self._result((text,), model="python-docx-1")
            if artifact.mime_type in _IMAGE_MIMES:
                text = await self._tesseract(path)
                return self._result((text,), model="tesseract-5")
        raise UnsupportedInputError("local OCR does not support this artifact type")

    async def _read_text(self, artifact: Artifact) -> str:
        content = bytearray()
        async for chunk in self._store.read_chunks(artifact):
            content.extend(chunk)
            if len(content) > self._max_characters * 4:
                raise LimitExceededError("text input exceeds the OCR byte budget")
        try:
            return bytes(content).decode("utf-8")
        except UnicodeDecodeError as error:
            raise UnsupportedInputError("text input is not valid UTF-8") from error

    def _pdf_text(self, path: Path) -> tuple[str, ...]:
        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise UnsupportedInputError("encrypted PDF is not supported for OCR")
            if not reader.pages or len(reader.pages) > self._max_pages:
                raise LimitExceededError("PDF page count exceeds the OCR limit")
            return tuple(page.extract_text() or "" for page in reader.pages)
        except (LimitExceededError, UnsupportedInputError):
            raise
        except Exception as error:
            raise UnsupportedInputError("PDF cannot be read for OCR") from error

    def _docx_text(self, path: Path) -> str:
        validate_zip_archive(
            path,
            max_entries=self._max_archive_entries,
            max_uncompressed_bytes=self._max_archive_uncompressed_bytes,
            required_entry="word/document.xml",
        )
        try:
            return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)
        except Exception as error:
            raise UnsupportedInputError("DOCX cannot be read for OCR") from error

    async def _ocr_pdf(self, path: Path) -> tuple[str, ...]:
        with tempfile.TemporaryDirectory(prefix="diva-ocr-") as directory:
            output_prefix = Path(directory) / "page"
            result = await self._runner.run(
                ProcessRequest(
                    (
                        "pdftoppm",
                        "-png",
                        "-f",
                        "1",
                        "-l",
                        str(self._max_pages),
                        str(path),
                        str(output_prefix),
                    ),
                    self._timeout,
                    stdout_limit_bytes=64 * 1024,
                    stderr_limit_bytes=256 * 1024,
                )
            )
            if result.returncode != 0:
                raise UnsupportedInputError("PDF could not be rendered for OCR")
            images = sorted(Path(directory).glob("page-*.png"))
            if not images:
                raise UnsupportedInputError("PDF rendering produced no OCR pages")
            return tuple([await self._tesseract(image) for image in images])

    async def _tesseract(self, path: Path) -> str:
        result = await self._runner.run(
            ProcessRequest(
                ("tesseract", str(path), "stdout", "-l", self._languages),
                self._timeout,
                stdout_limit_bytes=self._max_characters,
                stderr_limit_bytes=256 * 1024,
            )
        )
        if result.returncode != 0:
            raise UnsupportedInputError("tesseract could not recognize the document")
        try:
            return result.stdout.decode("utf-8")
        except UnicodeDecodeError as error:
            raise UnsupportedInputError("tesseract returned invalid UTF-8") from error

    def _result(self, texts: Iterable[str], *, model: str) -> OCRResult:
        cleaned = tuple(text.strip() for text in texts)
        if not cleaned or any(not text for text in cleaned):
            raise UnsupportedInputError("OCR found no readable text")
        if sum(len(text) for text in cleaned) > self._max_characters:
            raise LimitExceededError("OCR text exceeds the character budget")
        return OCRResult(
            tuple(OCRPage(index, text) for index, text in enumerate(cleaned, start=1)),
            self.provider_id,
            model,
            len(cleaned),
            0,
        )
