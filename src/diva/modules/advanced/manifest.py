"""Declarative advanced document and image AI capabilities."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def advanced_capabilities(
    *,
    ocr_enabled: bool,
    document_ai_enabled: bool,
    image_ai_enabled: bool,
) -> tuple[Capability, ...]:
    definitions = (
        (
            "ocr",
            (ArtifactKind.DOCUMENT, ArtifactKind.IMAGE, ArtifactKind.TEXT),
            ArtifactKind.TEXT,
            ocr_enabled,
            "ocr.page",
        ),
        (
            "understand",
            (ArtifactKind.DOCUMENT, ArtifactKind.TEXT),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "compare",
            (ArtifactKind.DOCUMENT, ArtifactKind.TEXT),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "extract",
            (ArtifactKind.DOCUMENT, ArtifactKind.TEXT),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "comments_analyze",
            (ArtifactKind.TEXT,),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "comments_summary",
            (ArtifactKind.TEXT,),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "comments_popular",
            (ArtifactKind.TEXT,),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        (
            "comments_answer",
            (ArtifactKind.TEXT,),
            ArtifactKind.TEXT,
            document_ai_enabled,
            "model_token",
        ),
        ("upscale", (ArtifactKind.IMAGE,), ArtifactKind.IMAGE, image_ai_enabled, "generated_image"),
        (
            "remove_background",
            (ArtifactKind.IMAGE,),
            ArtifactKind.IMAGE,
            image_ai_enabled,
            "generated_image",
        ),
        ("style", (ArtifactKind.IMAGE,), ArtifactKind.IMAGE, image_ai_enabled, "generated_image"),
        (
            "generate",
            (ArtifactKind.IMAGE,),
            ArtifactKind.IMAGE,
            image_ai_enabled,
            "generated_image",
        ),
    )
    return tuple(
        Capability(
            id=f"advanced.{operation}",
            module="advanced",
            input_kinds=input_kinds,
            output_kinds=(output_kind,),
            resource_class=ResourceClass.EXTERNAL_AI,
            queue="external_ai",
            timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="advanced_ai",
            usage_unit=usage_unit,
        )
        for operation, input_kinds, output_kind, enabled, usage_unit in definitions
    )
