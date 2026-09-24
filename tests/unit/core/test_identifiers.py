"""Identifier generation and parsing behavior."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.core.errors import ValidationError
from diva.core.identifiers import (
    ArtifactId,
    ChatId,
    JobId,
    OperationId,
    SegmentId,
    TranscriptId,
    UserId,
)


@given(st.uuids(version=4))
def test_operation_id_canonical_round_trip(value: UUID) -> None:
    identifier = OperationId(value)

    assert OperationId.parse(str(identifier)) == identifier


def test_identifier_generation_uses_injected_factory() -> None:
    value = UUID("4817b27d-13f9-44f4-bf0e-8c78348bd41e")

    assert ArtifactId.new(lambda: value) == ArtifactId(value)
    assert JobId.new(lambda: value) == JobId(value)
    assert TranscriptId.new(lambda: value) == TranscriptId(value)
    assert SegmentId.new(lambda: value) == SegmentId(value)


@pytest.mark.parametrize("value", [UUID(int=0), UUID("12345678-1234-1234-1234-123456789abc")])
def test_identifier_rejects_non_version_four_uuid(value: UUID) -> None:
    with pytest.raises(ValidationError, match="version 4"):
        OperationId(value)


@pytest.mark.parametrize("raw", ["", "not-a-uuid", None])
def test_identifier_rejects_invalid_text(raw: str | None) -> None:
    with pytest.raises(ValidationError, match="valid UUID"):
        OperationId.parse(raw)  # type: ignore[arg-type]  # runtime input boundary


def test_identifier_rejects_noncanonical_text() -> None:
    raw = str(uuid4()).replace("-", "")

    with pytest.raises(ValidationError, match="canonical"):
        OperationId.parse(raw)


@pytest.mark.parametrize("value", [0, -1, True])
def test_user_id_must_be_positive_integer(value: int) -> None:
    with pytest.raises(ValidationError, match="positive integer"):
        UserId(value)


def test_user_id_has_stable_string_form() -> None:
    assert str(UserId(99)) == "99"


@pytest.mark.parametrize("value", [0, True])
def test_chat_id_must_be_nonzero_integer(value: int) -> None:
    with pytest.raises(ValidationError, match="non-zero integer"):
        ChatId(value)


@pytest.mark.parametrize("value", [42, -100123456])
def test_chat_id_accepts_private_and_group_identifiers(value: int) -> None:
    assert str(ChatId(value)) == str(value)
