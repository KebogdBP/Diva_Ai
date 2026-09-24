"""Declarative summary, chapter and grounded-answer capabilities."""

from __future__ import annotations

from datetime import timedelta

from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, ResourceClass, RetryPolicy


def knowledge_capabilities(*, enabled: bool) -> tuple[Capability, ...]:
    return tuple(
        Capability(
            id=f"knowledge.{operation}",
            module="knowledge",
            input_kinds=(ArtifactKind.TEXT,),
            output_kinds=(ArtifactKind.TEXT,),
            resource_class=ResourceClass.EXTERNAL_AI,
            queue="external_ai",
            timeout=timedelta(minutes=30),
            retry_policy=RetryPolicy.TRANSIENT,
            enabled=enabled,
            entitlement="knowledge.basic",
            usage_unit="model_token",
        )
        for operation in ("summary", "chapters", "answer")
    )
