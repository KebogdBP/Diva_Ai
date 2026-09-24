"""Declarative image capability manifest."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def image_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    return tuple(
        Capability(
            id=f"image.{operation}",
            module="image",
            input_kinds=(ArtifactKind.IMAGE,),
            output_kinds=(output,),
            resource_class=ResourceClass.CPU_DOCUMENTS,
            queue="documents_cpu",
            timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy.NONE,
            enabled=enabled,
            entitlement="image.basic",
            usage_unit="pixel",
        )
        for operation, output in (
            ("inspect", ArtifactKind.TEXT),
            ("resize", ArtifactKind.IMAGE),
            ("compress", ArtifactKind.IMAGE),
            ("convert", ArtifactKind.IMAGE),
            ("crop", ArtifactKind.IMAGE),
            ("rotate", ArtifactKind.IMAGE),
            ("strip_metadata", ArtifactKind.IMAGE),
        )
    )
