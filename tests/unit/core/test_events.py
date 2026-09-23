"""Structured operation event contract tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from diva.core.errors import ValidationError
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, OperationId


def make_event(**overrides: object) -> OperationEvent:
    values: dict[str, object] = {
        "id": EventId(UUID("727c82bf-5f8f-4d00-8a76-666b58b01644")),
        "operation_id": OperationId(UUID("8c7a8b0e-a7d4-4e1d-a112-65494d5ebca1")),
        "event_type": "operation.created",
        "occurred_at": datetime(2026, 9, 23, 21, tzinfo=timezone(timedelta(hours=3))),
        "data": {"attempt": 1, "cached": False, "detail": None, "duration": 0.5},
    }
    values.update(overrides)
    return OperationEvent(**values)  # type: ignore[arg-type]  # boundary validation inputs


def test_event_normalizes_time_and_freezes_copied_data() -> None:
    data = {"stage": "accepted"}
    event = make_event(event_type="  operation.accepted  ", data=data)
    data["stage"] = "changed"

    assert event.event_type == "operation.accepted"
    assert event.occurred_at == datetime(2026, 9, 23, 18, tzinfo=UTC)
    assert event.data == {"stage": "accepted"}
    with pytest.raises(TypeError):
        event.data["stage"] = "changed"  # type: ignore[index]  # immutable at runtime


def test_event_rejects_empty_type() -> None:
    with pytest.raises(ValidationError, match="event type"):
        make_event(event_type="   ")


@pytest.mark.parametrize("key", ["  ", 1])
def test_event_rejects_invalid_data_key(key: object) -> None:
    with pytest.raises(ValidationError, match="keys"):
        make_event(data={key: "value"})


def test_event_rejects_nested_data() -> None:
    with pytest.raises(ValidationError, match="JSON scalars"):
        make_event(data={"nested": {"secret": "value"}})


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_event_rejects_non_finite_number(value: float) -> None:
    with pytest.raises(ValidationError, match="finite"):
        make_event(data={"duration": value})
