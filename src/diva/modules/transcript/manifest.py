"""Declarative transcript capability manifest."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def transcript_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    return (
        Capability(
            id="transcript.create",
            module="transcript",
            input_kinds=(ArtifactKind.AUDIO, ArtifactKind.VIDEO),
            output_kinds=(ArtifactKind.TEXT, ArtifactKind.DOCUMENT),
            resource_class=ResourceClass.EXTERNAL_AI,
            queue="external_ai",
            timeout=timedelta(hours=4),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="transcript.basic",
            usage_unit="audio_millisecond",
        ),
    )
