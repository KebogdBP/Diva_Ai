"""Typed document use cases over the provider-neutral processor port."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from diva.application.ports.documents import (
    DocumentProcessor,
    DocumentTransform,
    DocumentTransformKind,
)
from diva.application.ports.files import ContentSource, IncomingContent
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.documents import DocumentInfo, PageSelection
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError


class DocumentService:
    def __init__(
        self,
        processor: DocumentProcessor,
        *,
        max_inputs: int = 20,
        max_pages: int = 500,
    ) -> None:
        if max_inputs <= 0 or max_pages <= 0:
            raise ValidationError("document limits must be positive")
        self._processor = processor
        self._max_inputs = max_inputs
        self._max_pages = max_pages

    async def inspect(self, artifact: Artifact) -> DocumentInfo:
        _require_kind(artifact, {ArtifactKind.DOCUMENT, ArtifactKind.TEXT})
        info = await self._processor.inspect(artifact)
        if info.encrypted:
            raise UnsupportedInputError("encrypted documents are not supported")
        if info.page_count is not None and info.page_count > self._max_pages:
            raise LimitExceededError("document page count exceeds configured limit")
        return info

    async def inspect_report(self, artifact: Artifact) -> ContentSource:
        info = await self.inspect(artifact)
        pages = "unknown" if info.page_count is None else str(info.page_count)
        title = info.title or "none"
        content = (
            f"Format: {info.format}\nPages: {pages}\nEncrypted: {info.encrypted}\nTitle: {title}\n"
        ).encode()
        return _BytesSource("document-info.txt", "text/plain", content)

    async def merge_pdf(self, artifacts: tuple[Artifact, ...]) -> ContentSource:
        await self._validate_many(artifacts, {ArtifactKind.DOCUMENT}, require_pdf=True)
        return self._processor.transform(
            artifacts,
            DocumentTransform(DocumentTransformKind.MERGE_PDF),
        )

    async def split_pdf(self, artifact: Artifact) -> ContentSource:
        await self._validate_pdf(artifact)
        return self._one(artifact, DocumentTransformKind.SPLIT_PDF)

    async def extract_pages(
        self,
        artifact: Artifact,
        selection: PageSelection,
    ) -> ContentSource:
        info = await self._validate_pdf(artifact)
        _validate_selection(selection, info, complete=False)
        return self._one(artifact, DocumentTransformKind.EXTRACT_PAGES, selection)

    async def remove_pages(
        self,
        artifact: Artifact,
        selection: PageSelection,
    ) -> ContentSource:
        info = await self._validate_pdf(artifact)
        _validate_selection(selection, info, complete=False)
        if info.page_count is not None and len(set(selection.pages)) >= info.page_count:
            raise ValidationError("cannot remove every PDF page")
        return self._one(artifact, DocumentTransformKind.REMOVE_PAGES, selection)

    async def reorder_pages(
        self,
        artifact: Artifact,
        selection: PageSelection,
    ) -> ContentSource:
        info = await self._validate_pdf(artifact)
        _validate_selection(selection, info, complete=True)
        return self._one(artifact, DocumentTransformKind.REORDER_PAGES, selection)

    async def pdf_to_images(self, artifact: Artifact) -> ContentSource:
        await self._validate_pdf(artifact)
        return self._one(artifact, DocumentTransformKind.PDF_TO_IMAGES)

    async def images_to_pdf(self, artifacts: tuple[Artifact, ...]) -> ContentSource:
        self._validate_count(artifacts)
        for artifact in artifacts:
            _require_kind(artifact, {ArtifactKind.IMAGE})
        return self._processor.transform(
            artifacts,
            DocumentTransform(DocumentTransformKind.IMAGES_TO_PDF),
        )

    async def to_pdf(self, artifact: Artifact) -> ContentSource:
        _require_kind(artifact, {ArtifactKind.DOCUMENT, ArtifactKind.TEXT})
        if artifact.mime_type not in {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/zip",
            "text/plain",
        }:
            raise UnsupportedInputError("only DOCX and TXT can be converted to PDF")
        return self._one(artifact, DocumentTransformKind.TO_PDF)

    async def sign_pdf(self, artifact: Artifact, signature: str) -> ContentSource:
        await self._validate_pdf(artifact)
        return self._processor.transform(
            (artifact,),
            DocumentTransform(DocumentTransformKind.SIGN_PDF, signature=signature),
        )

    async def _validate_pdf(self, artifact: Artifact) -> DocumentInfo:
        _require_kind(artifact, {ArtifactKind.DOCUMENT})
        if artifact.mime_type != "application/pdf":
            raise UnsupportedInputError("document capability requires a PDF artifact")
        return await self.inspect(artifact)

    async def _validate_many(
        self,
        artifacts: tuple[Artifact, ...],
        kinds: set[ArtifactKind],
        *,
        require_pdf: bool,
    ) -> None:
        self._validate_count(artifacts)
        total_pages = 0
        for artifact in artifacts:
            _require_kind(artifact, kinds)
            if require_pdf and artifact.mime_type != "application/pdf":
                raise UnsupportedInputError("merge accepts only PDF artifacts")
            info = await self.inspect(artifact)
            total_pages += info.page_count or 0
        if total_pages > self._max_pages:
            raise LimitExceededError("combined PDF page count exceeds configured limit")

    def _validate_count(self, artifacts: tuple[Artifact, ...]) -> None:
        if not artifacts:
            raise ValidationError("document operation requires at least one input")
        if len(artifacts) > self._max_inputs:
            raise LimitExceededError("document input count exceeds configured limit")

    def _one(
        self,
        artifact: Artifact,
        kind: DocumentTransformKind,
        selection: PageSelection | None = None,
    ) -> ContentSource:
        return self._processor.transform((artifact,), DocumentTransform(kind, selection))


def _validate_selection(
    selection: PageSelection,
    info: DocumentInfo,
    *,
    complete: bool,
) -> None:
    if len(set(selection.pages)) != len(selection.pages):
        raise ValidationError("PDF page selection must not contain duplicates")
    if info.page_count is None:
        raise ValidationError("PDF page count is unavailable")
    if any(page > info.page_count for page in selection.pages):
        raise ValidationError("PDF page selection exceeds page count")
    if complete and set(selection.pages) != set(range(1, info.page_count + 1)):
        raise ValidationError("PDF reorder must contain every page exactly once")


def _require_kind(artifact: Artifact, allowed: set[ArtifactKind]) -> None:
    if artifact.kind not in allowed:
        raise UnsupportedInputError("document capability does not support this artifact kind")


class _BytesSource:
    def __init__(self, filename: str, mime_type: str, content: bytes) -> None:
        self._filename = filename
        self._mime_type = mime_type
        self._content = content

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._content

        yield IncomingContent(self._filename, self._mime_type, len(self._content), chunks())
