"""Declarative Audio capability manifests."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def audio_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    capabilities = [
        _audio("audio.inspect", ArtifactKind.TEXT, timedelta(seconds=30), enabled),
        _audio("audio.convert", ArtifactKind.AUDIO, timedelta(minutes=15), enabled),
        _audio("audio.compress", ArtifactKind.AUDIO, timedelta(minutes=15), enabled),
        _audio("audio.trim", ArtifactKind.AUDIO, timedelta(minutes=15), enabled),
        Capability(
            id="audio.extract_from_video",
            module="audio",
            input_kinds=(ArtifactKind.VIDEO,),
            output_kinds=(ArtifactKind.AUDIO,),
            resource_class=ResourceClass.CPU_MEDIA,
            queue="media_cpu",
            timeout=timedelta(minutes=20),
            retry_policy=RetryPolicy.NONE,
            enabled=enabled,
            entitlement="audio.basic",
            usage_unit="processing_second",
        ),
        Capability(
            id="audio.download",
            module="audio",
            input_kinds=(ArtifactKind.TEXT,),
            output_kinds=(ArtifactKind.AUDIO,),
            resource_class=ResourceClass.NETWORK,
            queue="network",
            timeout=timedelta(minutes=20),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="audio.basic",
            usage_unit="download_byte",
        ),
    ]
    return tuple(capabilities)


def _audio(
    capability_id: str,
    output_kind: ArtifactKind,
    timeout: timedelta,
    enabled: bool,
) -> Capability:
    return Capability(
        id=capability_id,
        module="audio",
        input_kinds=(ArtifactKind.AUDIO,),
        output_kinds=(output_kind,),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        timeout=timeout,
        retry_policy=RetryPolicy.NONE,
        enabled=enabled,
        entitlement="audio.basic",
        usage_unit="processing_second",
    )
