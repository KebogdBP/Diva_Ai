"""Deterministic fixtures for core domain tests."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.operations import Operation


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 9, 23, 18, 0, tzinfo=UTC)


@pytest.fixture
def operation_id() -> OperationId:
    return OperationId(UUID("8c7a8b0e-a7d4-4e1d-a112-65494d5ebca1"))


@pytest.fixture
def artifact_id() -> ArtifactId:
    return ArtifactId(UUID("69f6886d-d966-48ae-b3a8-0a80ea592389"))


@pytest.fixture
def user_id() -> UserId:
    return UserId(42)


@pytest.fixture
def operation(operation_id: OperationId, user_id: UserId, now: datetime) -> Operation:
    return Operation.create(
        operation_id=operation_id,
        owner_user_id=user_id,
        capability_id="video.trim",
        idempotency_key="telegram:update:100",
        now=now,
    )
