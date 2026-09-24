"""Port for bounded document inspection and transformations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.ports.files import ContentSource
from diva.core.artifacts import Artifact
from diva.core.documents import DocumentInfo, PageSelection
from diva.core.errors import ValidationError


class DocumentTransformKind(StrEnum):
    MERGE_PDF = "merge_pdf"
    SPLIT_PDF = "split_pdf"
    EXTRACT_PAGES = "extract_pages"
    REMOVE_PAGES = "remove_pages"
    REORDER_PAGES = "reorder_pages"
    PDF_TO_IMAGES = "pdf_to_images"
    IMAGES_TO_PDF = "images_to_pdf"
    TO_PDF = "to_pdf"
    SIGN_PDF = "sign_pdf"


@dataclass(frozen=True, slots=True)
class DocumentTransform:
    kind: DocumentTransformKind
    selection: PageSelection | None = None
    signature: str | None = None

    def __post_init__(self) -> None:
        signature = None if self.signature is None else self.signature.strip()
        if self.kind is DocumentTransformKind.SIGN_PDF and not signature:
            raise ValidationError("visual signature must not be empty")
        if signature is not None and len(signature) > 200:
            raise ValidationError("visual signature is too long")
        object.__setattr__(self, "signature", signature)


class DocumentProcessor(Protocol):
    async def inspect(self, artifact: Artifact) -> DocumentInfo: ...

    def transform(
        self,
        artifacts: tuple[Artifact, ...],
        request: DocumentTransform,
    ) -> ContentSource: ...
