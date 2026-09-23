"""Capability manifest and registry tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, CapabilityRegistry, ResourceClass, RetryPolicy
from diva.core.errors import CapabilityNotFoundError, DuplicateCapabilityError, ValidationError


def capability(**overrides: Any) -> Capability:
    values: dict[str, Any] = {
        "id": "video.trim",
        "module": "video",
        "input_kinds": (ArtifactKind.VIDEO,),
        "output_kinds": (ArtifactKind.VIDEO,),
        "resource_class": ResourceClass.CPU_MEDIA,
        "queue": "media_cpu",
        "timeout": timedelta(minutes=20),
        "retry_policy": RetryPolicy.NONE,
        "enabled": True,
        "entitlement": "video.basic",
        "usage_unit": "processing_second",
    }
    values.update(overrides)
    return Capability(**values)


@pytest.mark.parametrize(
    "capability_id", ["", "trim", "Video.trim", "video.Trim", "video.trim.more"]
)
def test_capability_rejects_invalid_id(capability_id: str) -> None:
    with pytest.raises(ValidationError, match=r"module.operation"):
        capability(id=capability_id)


def test_capability_rejects_invalid_module() -> None:
    with pytest.raises(ValidationError, match="lowercase identifier"):
        capability(id="video.trim", module="Video")


def test_capability_id_must_match_module() -> None:
    with pytest.raises(ValidationError, match="prefix"):
        capability(id="audio.trim", module="video")


@pytest.mark.parametrize("field", ["input_kinds", "output_kinds"])
def test_capability_requires_artifact_kinds(field: str) -> None:
    with pytest.raises(ValidationError, match="at least one"):
        capability(**{field: ()})


@pytest.mark.parametrize("field", ["queue", "entitlement", "usage_unit"])
def test_capability_rejects_empty_operational_field(field: str) -> None:
    with pytest.raises(ValidationError, match="must not be empty"):
        capability(**{field: "  "})


def test_capability_requires_positive_timeout() -> None:
    with pytest.raises(ValidationError, match="positive"):
        capability(timeout=timedelta(0))


def test_registry_returns_sorted_capabilities_and_filters_disabled() -> None:
    audio = capability(
        id="audio.trim",
        module="audio",
        input_kinds=(ArtifactKind.AUDIO,),
        output_kinds=(ArtifactKind.AUDIO,),
        enabled=False,
    )
    video = capability()
    registry = CapabilityRegistry((video, audio))

    assert registry.get("video.trim") is video
    assert registry.all() == (audio, video)
    assert registry.all(enabled_only=True) == (video,)


def test_registry_can_register_incrementally() -> None:
    registry = CapabilityRegistry()
    manifest = capability()

    registry.register(manifest)

    assert registry.get(manifest.id) is manifest


def test_registry_rejects_duplicate_id() -> None:
    manifest = capability()

    with pytest.raises(DuplicateCapabilityError, match="already registered"):
        CapabilityRegistry((manifest, manifest))


def test_registry_reports_missing_capability() -> None:
    with pytest.raises(CapabilityNotFoundError, match="not registered"):
        CapabilityRegistry().get("video.trim")
