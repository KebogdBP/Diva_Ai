"""Persistent idempotency ledger around external delivery side effects."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

from diva.application.ports.files import ArtifactDelivery, DeliveryReceipt, DeliveryTarget
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact
from diva.core.delivery import DeliveryRecord, DeliveryStatus
from diva.core.errors import ConflictError, DeliveryReconciliationRequiredError
from diva.core.events import OperationEvent
from diva.core.identifiers import EventId, OperationId, UuidFactory
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]
type IdempotentSender = Callable[[str], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class DeliveryLedgerResult:
    record: DeliveryRecord
    duplicate: bool


class DeliveryLedgerService:
    """Call a sender that deduplicates requests by the supplied stable key."""

    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        clock: Clock,
        uuid_factory: UuidFactory,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._uuid_factory = uuid_factory

    async def deliver_once(
        self,
        *,
        idempotency_key: str,
        operation_id: OperationId,
        target: str,
        sender: IdempotentSender,
        resume_reserved: bool = False,
    ) -> DeliveryLedgerResult:
        requested = DeliveryRecord.reserve(
            idempotency_key,
            operation_id,
            target,
            now=self._clock.now(),
        )
        with self._unit_of_work_factory() as unit_of_work:
            record, created = unit_of_work.deliveries.get_or_add(requested)
            if record.operation_id != operation_id or record.target != requested.target:
                raise ConflictError("delivery idempotency key belongs to another request")
            if record.status is DeliveryStatus.SUCCEEDED:
                unit_of_work.commit()
                return DeliveryLedgerResult(record, True)
            if not created and not resume_reserved:
                raise ConflictError("delivery is already reserved")
            if created:
                self._event(unit_of_work, record, "delivery.reserved")
            unit_of_work.commit()

        external_id = await sender(record.idempotency_key)
        with self._unit_of_work_factory() as unit_of_work:
            current = unit_of_work.deliveries.get(record.idempotency_key)
            if current is None:
                raise ConflictError("delivery reservation disappeared")
            completed = current.succeed(external_id, at=self._clock.now())
            if completed is not current:
                unit_of_work.deliveries.save(
                    completed,
                    expected_updated_at=current.updated_at,
                )
                self._event(unit_of_work, completed, "delivery.succeeded")
            unit_of_work.commit()
        return DeliveryLedgerResult(completed, False)

    def _event(
        self,
        unit_of_work: UnitOfWork,
        record: DeliveryRecord,
        event_type: str,
    ) -> None:
        unit_of_work.operation_events.append(
            OperationEvent(
                EventId.new(self._uuid_factory),
                record.operation_id,
                event_type,
                self._clock.now(),
                {
                    "idempotency_key": record.idempotency_key,
                    "target": record.target,
                },
            )
        )


class LedgeredArtifactDelivery:
    """Prevent repeated operation delivery even when a durable job is replayed."""

    def __init__(self, ledger: DeliveryLedgerService, delegate: ArtifactDelivery) -> None:
        self._ledger = ledger
        self._delegate = delegate

    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt:
        delivered: DeliveryReceipt | None = None

        async def sender(idempotency_key: str) -> str:
            nonlocal delivered
            delivered = await self._delegate.deliver(artifact, target)
            return delivered.external_id

        try:
            result = await self._ledger.deliver_once(
                idempotency_key=f"operation:{artifact.operation_id}:chat:{target.chat_id}",
                operation_id=artifact.operation_id,
                target=f"chat:{target.chat_id}",
                sender=sender,
            )
        except ConflictError as error:
            raise DeliveryReconciliationRequiredError("delivery requires reconciliation") from error
        if delivered is not None:
            return delivered
        return DeliveryReceipt(cast(str, result.record.external_id), False)
