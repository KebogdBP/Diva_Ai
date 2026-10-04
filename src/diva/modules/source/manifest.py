"""Capabilities for text extracted from public media URLs."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def source_capabilities(
    *,
    transcription_enabled: bool,
    comments_enabled: bool,
    comments_translation_enabled: bool = False,
) -> tuple[Capability, ...]:
    comments_resource = (
        ResourceClass.EXTERNAL_AI if comments_translation_enabled else ResourceClass.NETWORK
    )
    return (
        Capability(
            id="source.transcript",
            module="source",
            input_kinds=(ArtifactKind.VIDEO, ArtifactKind.AUDIO),
            output_kinds=(ArtifactKind.TEXT,),
            resource_class=ResourceClass.EXTERNAL_AI,
            queue="external_ai",
            timeout=timedelta(hours=4),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=transcription_enabled,
            entitlement="transcript.basic",
            usage_unit="audio_millisecond",
        ),
        Capability(
            id="source.comments",
            module="source",
            input_kinds=(ArtifactKind.VIDEO,),
            output_kinds=(ArtifactKind.TEXT,),
            resource_class=comments_resource,
            queue="external_ai" if comments_translation_enabled else "network",
            timeout=(
                timedelta(minutes=30) if comments_translation_enabled else timedelta(minutes=10)
            ),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=comments_enabled,
            entitlement="media.basic",
            usage_unit="request",
        ),
    )
