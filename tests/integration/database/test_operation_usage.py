from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.usage import OperationUsageService
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.identifiers import OperationId, UserId
from diva.core.operations import Operation
from diva.core.usage import OperationUsage
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

ROOT = Path(__file__).parents[3]
MIGRATIONS = ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 18, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("10000000-0000-4000-8000-000000000001"))


def setup(tmp_path: Path):
    database = tmp_path / "usage.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    operation = Operation.create(
        operation_id=OPERATION_ID,
        owner_user_id=UserId(42),
        capability_id="advanced.document.extract",
        idempotency_key="usage:1",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.commit()
    return factory, OperationUsageService(lambda: SQLiteUnitOfWork(factory))


def usage(*, key: str = "model", cost: int = 17) -> OperationUsage:
    return OperationUsage(OPERATION_ID, key, "openai", "model-v1", 10, 5, cost, NOW)


def test_usage_is_idempotent_persistent_and_totalled(tmp_path: Path) -> None:
    factory, service = setup(tmp_path)
    assert service.record(usage())[1]
    assert not service.record(usage())[1]
    service.record(
        OperationUsage(
            OPERATION_ID,
            "ocr",
            "local",
            "tesseract-5",
            2,
            3,
            0,
            NOW + timedelta(seconds=1),
        )
    )

    restarted = OperationUsageService(lambda: SQLiteUnitOfWork(factory))
    assert [item.usage_key for item in restarted.list(OPERATION_ID)] == ["model", "ocr"]
    assert restarted.total(OPERATION_ID).cost_microunits == 17
    assert restarted.total(OPERATION_ID).input_units == 12


def test_usage_rejects_conflicting_replay_and_missing_operation(tmp_path: Path) -> None:
    _, service = setup(tmp_path)
    service.record(usage())
    with pytest.raises(ConflictError, match="different data"):
        service.record(usage(cost=18))
    missing = OperationId(UUID("10000000-0000-4000-8000-000000000099"))
    with pytest.raises(NotFoundError):
        service.list(missing)


@pytest.mark.parametrize("value", [-1, 1.5, True])
def test_usage_rejects_non_integer_or_negative_cost(value: object) -> None:
    with pytest.raises(ValidationError, match="non-negative integers"):
        OperationUsage(
            OPERATION_ID,
            "model",
            "openai",
            "model-v1",
            0,
            0,
            value,  # type: ignore[arg-type]
            NOW,
        )
