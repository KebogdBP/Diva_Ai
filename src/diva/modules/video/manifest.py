"""Declarative Video capability manifests."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def video_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    return (
        _video("video.inspect", ArtifactKind.TEXT, timedelta(seconds=30), enabled),
        _video("video.convert", ArtifactKind.VIDEO, timedelta(minutes=20), enabled),
        _video("video.trim", ArtifactKind.VIDEO, timedelta(minutes=20), enabled),
        _video("video.gif", ArtifactKind.IMAGE, timedelta(minutes=10), enabled),
        Capability(
            id="video.download",
            module="video",
            input_kinds=(ArtifactKind.TEXT,),
            output_kinds=(ArtifactKind.VIDEO,),
            resource_class=ResourceClass.NETWORK,
            queue="network",
            timeout=timedelta(minutes=20),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="video.basic",
            usage_unit="download_byte",
        ),
    )


def _video(
    capability_id: str,
    output_kind: ArtifactKind,
    timeout: timedelta,
    enabled: bool,
) -> Capability:
    return Capability(
        id=capability_id,
        module="video",
        input_kinds=(ArtifactKind.VIDEO,),
        output_kinds=(output_kind,),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        timeout=timeout,
        retry_policy=RetryPolicy.NONE,
        enabled=enabled,
        entitlement="video.basic",
        usage_unit="processing_second",
    )
