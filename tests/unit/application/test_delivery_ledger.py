from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.delivery_ledger import DeliveryLedgerService, LedgeredArtifactDelivery
from diva.application.ports.files import DeliveryReceipt, DeliveryTarget
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.delivery import DeliveryRecord, DeliveryStatus
from diva.core.errors import ConflictError, DeliveryReconciliationRequiredError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


def setup_service(tmp_path: Path):
    database = tmp_path / "delivery-ledger.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    parent = Operation.create(
        operation_id=OPERATION_ID,
        owner_user_id=UserId(42),
        capability_id="delivery.telegram",
        idempotency_key="operation:1",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(parent)
        unit_of_work.commit()
    return DeliveryLedgerService(lambda: SQLiteUnitOfWork(factory), Clock(), Ids()), factory


def test_success_is_persisted_and_duplicate_does_not_send(tmp_path: Path) -> None:
    service, factory = setup_service(tmp_path)
    calls = []

    async def sender(key: str) -> str:
        calls.append(key)
        return "message-1"

    first = asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=sender,
        )
    )
    duplicate = asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=sender,
        )
    )

    assert first.record.status is DeliveryStatus.SUCCEEDED
    assert not first.duplicate and duplicate.duplicate
    assert calls == ["delivery:1"]
    with SQLiteUnitOfWork(factory) as unit_of_work:
        events = unit_of_work.operation_events.list_for_operation(OPERATION_ID)
    assert [event.event_type for event in events] == [
        "delivery.reserved",
        "delivery.succeeded",
    ]


def test_crash_before_side_effect_requires_explicit_resume(tmp_path: Path) -> None:
    (
        service,
        _,
    ) = setup_service(tmp_path)

    async def crashed(key: str) -> str:
        raise RuntimeError("crash before send")

    with pytest.raises(RuntimeError):
        asyncio.run(
            service.deliver_once(
                idempotency_key="delivery:1",
                operation_id=OPERATION_ID,
                target="chat:100",
                sender=crashed,
            )
        )
    with pytest.raises(ConflictError, match="reserved"):
        asyncio.run(
            service.deliver_once(
                idempotency_key="delivery:1",
                operation_id=OPERATION_ID,
                target="chat:100",
                sender=crashed,
            )
        )

    async def recovered(key: str) -> str:
        return "message-1"

    result = asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=recovered,
            resume_reserved=True,
        )
    )
    assert result.record.external_id == "message-1"


def test_crash_after_side_effect_reuses_sender_idempotency_key(tmp_path: Path) -> None:
    service, _ = setup_service(tmp_path)
    effects: dict[str, str] = {}
    first_call = True

    async def idempotent_sender(key: str) -> str:
        nonlocal first_call
        external_id = effects.setdefault(key, "message-1")
        if first_call:
            first_call = False
            raise RuntimeError("crash after provider accepted request")
        return external_id

    with pytest.raises(RuntimeError):
        asyncio.run(
            service.deliver_once(
                idempotency_key="delivery:1",
                operation_id=OPERATION_ID,
                target="chat:100",
                sender=idempotent_sender,
            )
        )
    result = asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=idempotent_sender,
            resume_reserved=True,
        )
    )

    assert result.record.external_id == "message-1"
    assert effects == {"delivery:1": "message-1"}


def test_idempotency_key_cannot_be_reused_for_another_target(tmp_path: Path) -> None:
    service, _ = setup_service(tmp_path)

    async def sender(key: str) -> str:
        return "message-1"

    asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=sender,
        )
    )
    with pytest.raises(ConflictError, match="another request"):
        asyncio.run(
            service.deliver_once(
                idempotency_key="delivery:1",
                operation_id=OPERATION_ID,
                target="chat:200",
                sender=sender,
            )
        )


def test_concurrent_completion_is_accepted_without_second_record_update(tmp_path: Path) -> None:
    service, factory = setup_service(tmp_path)

    async def concurrently_completed(key: str) -> str:
        with SQLiteUnitOfWork(factory) as unit_of_work:
            current = unit_of_work.deliveries.get(key)
            assert current is not None
            completed = current.succeed("message-1", at=NOW)
            unit_of_work.deliveries.save(completed, expected_updated_at=current.updated_at)
            unit_of_work.commit()
        return "message-1"

    result = asyncio.run(
        service.deliver_once(
            idempotency_key="delivery:1",
            operation_id=OPERATION_ID,
            target="chat:100",
            sender=concurrently_completed,
        )
    )
    assert result.record.external_id == "message-1"


def test_disappearing_reservation_is_reported(tmp_path: Path) -> None:
    service, factory = setup_service(tmp_path)

    async def remove_reservation(key: str) -> str:
        connection = factory()
        connection.execute("DELETE FROM delivery_records WHERE idempotency_key = ?", (key,))
        connection.close()
        return "message-1"

    with pytest.raises(ConflictError, match="disappeared"):
        asyncio.run(
            service.deliver_once(
                idempotency_key="delivery:1",
                operation_id=OPERATION_ID,
                target="chat:100",
                sender=remove_reservation,
            )
        )


def test_artifact_delivery_uses_ledger_to_suppress_repeated_send(tmp_path: Path) -> None:
    service, _ = setup_service(tmp_path)
    calls = []

    class Delegate:
        async def deliver(self, artifact, target):
            calls.append((artifact, target))
            return DeliveryReceipt("message-1", True)

    artifact = Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        OPERATION_ID,
        UserId(42),
        ArtifactKind.VIDEO,
        ArtifactRole.RESULT,
        "workspaces/result",
        "result.mp4",
        "video/mp4",
        10,
        "a" * 64,
        NOW,
        NOW.replace(hour=13),
        {},
    )
    delivery = LedgeredArtifactDelivery(service, Delegate())
    first = asyncio.run(delivery.deliver(artifact, DeliveryTarget(100)))
    duplicate = asyncio.run(delivery.deliver(artifact, DeliveryTarget(100)))

    assert first == DeliveryReceipt("message-1", True)
    assert duplicate == DeliveryReceipt("message-1", False)
    assert len(calls) == 1


def test_artifact_delivery_maps_uncertain_reservation_to_delivery_error(tmp_path: Path) -> None:
    service, factory = setup_service(tmp_path)
    record = DeliveryRecord.reserve(
        f"operation:{OPERATION_ID}:chat:100",
        OPERATION_ID,
        "chat:100",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.deliveries.get_or_add(record)
        unit_of_work.commit()

    class Delegate:
        async def deliver(self, artifact, target):
            raise AssertionError("uncertain delivery must not be repeated")

    artifact = Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        OPERATION_ID,
        UserId(42),
        ArtifactKind.VIDEO,
        ArtifactRole.RESULT,
        "workspaces/result",
        "result.mp4",
        "video/mp4",
        10,
        "a" * 64,
        NOW,
        NOW.replace(hour=13),
        {},
    )
    with pytest.raises(DeliveryReconciliationRequiredError, match="reconciliation") as captured:
        asyncio.run(
            LedgeredArtifactDelivery(service, Delegate()).deliver(
                artifact,
                DeliveryTarget(100),
            )
        )
    assert not captured.value.retryable
