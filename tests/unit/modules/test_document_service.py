from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.application.ports.documents import DocumentTransformKind
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.documents import DocumentInfo, PageSelection
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.modules.documents.manifest import document_capabilities
from diva.modules.documents.service import DocumentService


class Processor:
    def __init__(self, pages: int = 3, *, encrypted: bool = False) -> None:
        self.info = DocumentInfo("pdf", None if encrypted else pages, encrypted)
        self.requests = []

    async def inspect(self, artifact):
        return self.info

    def transform(self, artifacts, request):
        self.requests.append((artifacts, request))
        return object()


def artifact(
    suffix: int = 1,
    *,
    kind: ArtifactKind = ArtifactKind.DOCUMENT,
    mime_type: str = "application/pdf",
) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID(f"20000000-0000-4000-8000-{suffix:012d}")),
        OperationId(UUID(f"10000000-0000-4000-8000-{suffix:012d}")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        f"workspaces/42/{suffix}/artifacts/input",
        "input.pdf",
        mime_type,
        100,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


def test_document_service_maps_every_transform_without_importing_images_module() -> None:
    processor = Processor()
    service = DocumentService(processor)
    pdf = artifact()
    asyncio.run(service.merge_pdf((pdf, artifact(2))))
    asyncio.run(service.split_pdf(pdf))
    asyncio.run(service.extract_pages(pdf, PageSelection((1, 3))))
    asyncio.run(service.remove_pages(pdf, PageSelection((2,))))
    asyncio.run(service.reorder_pages(pdf, PageSelection((3, 2, 1))))
    asyncio.run(service.pdf_to_images(pdf))
    asyncio.run(service.images_to_pdf((artifact(kind=ArtifactKind.IMAGE, mime_type="image/png"),)))
    text = artifact(kind=ArtifactKind.TEXT, mime_type="text/plain")
    asyncio.run(service.to_pdf(text))
    asyncio.run(service.sign_pdf(pdf, "Approved"))

    assert [request.kind for _, request in processor.requests] == list(DocumentTransformKind)


def test_document_service_validates_encryption_pages_inputs_and_selections() -> None:
    pdf = artifact()
    with pytest.raises(UnsupportedInputError, match="encrypted"):
        asyncio.run(DocumentService(Processor(encrypted=True)).inspect(pdf))
    with pytest.raises(LimitExceededError, match="page"):
        asyncio.run(DocumentService(Processor(4), max_pages=3).inspect(pdf))
    with pytest.raises(LimitExceededError, match="input"):
        asyncio.run(DocumentService(Processor(), max_inputs=1).merge_pdf((pdf, artifact(2))))
    with pytest.raises(ValidationError, match="duplicates"):
        asyncio.run(DocumentService(Processor()).extract_pages(pdf, PageSelection((1, 1))))
    with pytest.raises(ValidationError, match="every page"):
        asyncio.run(DocumentService(Processor()).reorder_pages(pdf, PageSelection((1, 2))))
    with pytest.raises(ValidationError, match="cannot remove"):
        asyncio.run(DocumentService(Processor(1)).remove_pages(pdf, PageSelection((1,))))


def test_document_service_rejects_wrong_kinds_formats_and_empty_inputs() -> None:
    service = DocumentService(Processor())
    with pytest.raises(UnsupportedInputError):
        asyncio.run(service.split_pdf(artifact(kind=ArtifactKind.IMAGE, mime_type="image/png")))
    with pytest.raises(UnsupportedInputError, match="DOCX and TXT"):
        asyncio.run(service.to_pdf(artifact()))
    with pytest.raises(ValidationError, match="at least one"):
        asyncio.run(service.images_to_pdf(()))
    with pytest.raises(ValidationError):
        DocumentService(Processor(), max_pages=0)


def test_document_service_rejects_non_pdf_merge_and_selection_boundaries() -> None:
    pdf = artifact()
    service = DocumentService(Processor())
    with pytest.raises(UnsupportedInputError, match="requires a PDF"):
        asyncio.run(
            service.split_pdf(artifact(mime_type="application/zip", kind=ArtifactKind.DOCUMENT))
        )
    with pytest.raises(UnsupportedInputError, match="merge"):
        asyncio.run(
            service.merge_pdf((artifact(mime_type="application/zip", kind=ArtifactKind.DOCUMENT),))
        )
    with pytest.raises(LimitExceededError, match="combined"):
        asyncio.run(DocumentService(Processor(3), max_pages=5).merge_pdf((pdf, artifact(2))))
    unknown_pages = Processor()
    unknown_pages.info = DocumentInfo("pdf", None, False)
    with pytest.raises(ValidationError, match="unavailable"):
        asyncio.run(DocumentService(unknown_pages).extract_pages(pdf, PageSelection((1,))))
    with pytest.raises(ValidationError, match="exceeds"):
        asyncio.run(service.extract_pages(pdf, PageSelection((4,))))


def test_document_inspect_report_and_manifest() -> None:
    service = DocumentService(Processor())
    source = asyncio.run(service.inspect_report(artifact()))

    async def read() -> bytes:
        async with source.open() as incoming:
            return b"".join([chunk async for chunk in incoming.chunks])

    assert "Pages: 3" in asyncio.run(read()).decode()
    capabilities = document_capabilities(enabled=False)
    assert len(capabilities) == 10
    assert all(item.queue == "documents_cpu" and not item.enabled for item in capabilities)
