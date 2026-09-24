"""Idempotent operation cost recording."""

from __future__ import annotations

from collections.abc import Callable

from diva.application.ports.transactions import UnitOfWork
from diva.core.errors import ConflictError, NotFoundError
from diva.core.identifiers import OperationId
from diva.core.usage import OperationUsage, OperationUsageTotal

type UnitOfWorkFactory = Callable[[], UnitOfWork]


class OperationUsageService:
    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def record(self, usage: OperationUsage) -> tuple[OperationUsage, bool]:
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.operations.get(usage.operation_id) is None:
                raise NotFoundError("usage operation does not exist")
            persisted, created = unit_of_work.operation_usage.get_or_add(usage)
            if not created and persisted != usage:
                raise ConflictError("operation usage key was reused with different data")
            unit_of_work.commit()
        return persisted, created

    def list(self, operation_id: OperationId) -> tuple[OperationUsage, ...]:
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.operations.get(operation_id) is None:
                raise NotFoundError("usage operation does not exist")
            records = tuple(unit_of_work.operation_usage.list_for_operation(operation_id))
        return records

    def total(self, operation_id: OperationId) -> OperationUsageTotal:
        return OperationUsageTotal.from_records(self.list(operation_id))
