"""Declarative document capability manifest."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def document_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    operations = (
        ("inspect", (ArtifactKind.DOCUMENT, ArtifactKind.TEXT), ArtifactKind.TEXT),
        ("merge_pdf", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("split_pdf", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("extract_pages", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("remove_pages", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("reorder_pages", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("pdf_to_images", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
        ("images_to_pdf", (ArtifactKind.IMAGE,), ArtifactKind.DOCUMENT),
        ("to_pdf", (ArtifactKind.DOCUMENT, ArtifactKind.TEXT), ArtifactKind.DOCUMENT),
        ("sign_pdf", (ArtifactKind.DOCUMENT,), ArtifactKind.DOCUMENT),
    )
    return tuple(
        Capability(
            id=f"document.{operation}",
            module="document",
            input_kinds=inputs,
            output_kinds=(output,),
            resource_class=ResourceClass.CPU_DOCUMENTS,
            queue="documents_cpu",
            timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy.NONE,
            enabled=enabled,
            entitlement="document.basic",
            usage_unit="page",
        )
        for operation, inputs, output in operations
    )
