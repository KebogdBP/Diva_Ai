from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.core.delivery import DeliveryRecord, DeliveryStatus
from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import OperationId

NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))


def reserved() -> DeliveryRecord:
    return DeliveryRecord.reserve(" delivery:1 ", OPERATION_ID, " chat:100 ", now=NOW)


def test_delivery_reservation_normalizes_and_succeeds_idempotently() -> None:
    record = reserved()
    succeeded = record.succeed(" message-1 ", at=NOW + timedelta(seconds=1))

    assert record.idempotency_key == "delivery:1"
    assert record.target == "chat:100"
    assert record.status is DeliveryStatus.RESERVED
    assert succeeded.status is DeliveryStatus.SUCCEEDED
    assert succeeded.external_id == "message-1"
    assert succeeded.succeed("message-1", at=NOW + timedelta(days=1)) is succeeded
    with pytest.raises(ConflictError):
        succeeded.succeed("message-2", at=NOW + timedelta(days=1))


@pytest.mark.parametrize(
    "build",
    [
        lambda: DeliveryRecord.reserve("", OPERATION_ID, "chat", now=NOW),
        lambda: DeliveryRecord.reserve("key", OPERATION_ID, "", now=NOW),
        lambda: replace(reserved(), updated_at=NOW - timedelta(seconds=1)),
        lambda: replace(reserved(), external_id="unexpected"),
        lambda: replace(reserved(), status=DeliveryStatus.SUCCEEDED),
    ],
)
def test_delivery_record_rejects_invalid_state(build) -> None:
    with pytest.raises(ValidationError):
        build()


def test_delivery_completion_rejects_backwards_time_and_empty_id() -> None:
    with pytest.raises(ValidationError, match="backwards"):
        reserved().succeed("message", at=NOW - timedelta(seconds=1))
    with pytest.raises(ValidationError, match="external ID"):
        reserved().succeed(" ", at=NOW)
