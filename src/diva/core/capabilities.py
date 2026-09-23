"""Declarative capability manifests and lookup registry."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from diva.core.artifacts import ArtifactKind
from diva.core.errors import CapabilityNotFoundError, DuplicateCapabilityError, ValidationError

_CAPABILITY_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]*")


class ResourceClass(StrEnum):
    INTERACTIVE = "interactive"
    NETWORK = "network"
    CPU_MEDIA = "cpu_media"
    CPU_DOCUMENTS = "cpu_documents"
    EXTERNAL_AI = "external_ai"
    DELIVERY = "delivery"


class RetryPolicy(StrEnum):
    NONE = "none"
    TRANSIENT = "transient"


@dataclass(frozen=True, slots=True)
class Capability:
    """Data-only description used by menus, queues, limits, billing and audit."""

    id: str
    module: str
    input_kinds: tuple[ArtifactKind, ...]
    output_kinds: tuple[ArtifactKind, ...]
    resource_class: ResourceClass
    queue: str
    timeout: timedelta
    retry_policy: RetryPolicy
    enabled: bool
    entitlement: str
    usage_unit: str

    def __post_init__(self) -> None:
        if _CAPABILITY_ID_PATTERN.fullmatch(self.id) is None:
            raise ValidationError("capability ID must have module.operation form")
        if _NAME_PATTERN.fullmatch(self.module) is None:
            raise ValidationError("capability module must be a lowercase identifier")
        if self.id.partition(".")[0] != self.module:
            raise ValidationError("capability ID prefix must match its module")
        if not self.input_kinds:
            raise ValidationError("capability must accept at least one artifact kind")
        if not self.output_kinds:
            raise ValidationError("capability must produce at least one artifact kind")
        if not self.queue.strip():
            raise ValidationError("capability queue must not be empty")
        if self.timeout <= timedelta(0):
            raise ValidationError("capability timeout must be positive")
        if not self.entitlement.strip():
            raise ValidationError("capability entitlement must not be empty")
        if not self.usage_unit.strip():
            raise ValidationError("capability usage unit must not be empty")


class CapabilityRegistry:
    """Registry supporting declarative extension without a central conditional."""

    def __init__(self, capabilities: tuple[Capability, ...] = ()) -> None:
        self._capabilities: dict[str, Capability] = {}
        for capability in capabilities:
            self.register(capability)

    def register(self, capability: Capability) -> None:
        if capability.id in self._capabilities:
            raise DuplicateCapabilityError(f"capability is already registered: {capability.id}")
        self._capabilities[capability.id] = capability

    def get(self, capability_id: str) -> Capability:
        try:
            return self._capabilities[capability_id]
        except KeyError as error:
            raise CapabilityNotFoundError(
                f"capability is not registered: {capability_id}"
            ) from error

    def all(self, *, enabled_only: bool = False) -> tuple[Capability, ...]:
        if enabled_only:
            return tuple(
                sorted(
                    (item for item in self._capabilities.values() if item.enabled),
                    key=lambda item: item.id,
                )
            )
        return tuple(sorted(self._capabilities.values(), key=lambda item: item.id))
