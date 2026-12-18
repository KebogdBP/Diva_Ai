"""Capability for deterministic text document exports."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def text_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    return (
        Capability(
            id="text.export",
            module="text",
            input_kinds=(ArtifactKind.TEXT,),
            output_kinds=(ArtifactKind.TEXT, ArtifactKind.DOCUMENT),
            resource_class=ResourceClass.CPU_DOCUMENTS,
            queue="documents_cpu",
            timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="documents",
            usage_unit="request",
        ),
    )
