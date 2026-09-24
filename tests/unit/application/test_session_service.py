from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.session_service import CancelOutcome, TelegramShellService
from diva.core.artifacts import ArtifactKind
from diva.core.capabilities import Capability, CapabilityRegistry, ResourceClass, RetryPolicy
from diva.core.errors import ForbiddenError, NotFoundError
from diva.core.identifiers import ChatId, JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.core.usage import OperationUsage
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


@dataclass(frozen=True)
class FixedClock:
    value: datetime

    def now(self) -> datetime:
        return self.value


@pytest.fixture
def service(tmp_path: Path) -> tuple[TelegramShellService, object]:
    database_path = tmp_path / "shell.sqlite3"
    connection = open_connection(database_path)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database_path)
    capability = Capability(
        id="video.trim",
        module="video",
        input_kinds=(ArtifactKind.VIDEO,),
        output_kinds=(ArtifactKind.VIDEO,),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        timeout=timedelta(minutes=10),
        retry_policy=RetryPolicy.NONE,
        enabled=True,
        entitlement="video.basic",
        usage_unit="processing_second",
    )
    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),
        FixedClock(NOW + timedelta(hours=1)),
        CapabilityRegistry((capability,)),
    )
    return shell, factory


def _operation(suffix: int, *, owner: int = 42, at: datetime = NOW) -> Operation:
    return Operation.create(
        operation_id=OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=UserId(owner),
        capability_id="video.trim",
        idempotency_key=f"telegram:{owner}:{suffix}",
        now=at,
    )


def test_start_persists_independent_chat_sessions_and_survives_restart(
    service: tuple[TelegramShellService, object],
) -> None:
    shell, factory = service
    asyncio.run(shell.start(UserId(42), ChatId(100)))
    asyncio.run(shell.start(UserId(42), ChatId(200)))
    asyncio.run(shell.start(UserId(42), ChatId(100)))

    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        first = unit_of_work.sessions.get(UserId(42), ChatId(100))
        second = unit_of_work.sessions.get(UserId(42), ChatId(200))

    assert first is not None and first.state == "ready"
    assert second is not None and second.state == "ready"


def test_help_and_status_use_registry_and_latest_owned_operation(
    service: tuple[TelegramShellService, object],
) -> None:
    shell, factory = service
    older = _operation(1)
    newest = _operation(2, at=NOW + timedelta(minutes=1))
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(older)
        unit_of_work.operations.get_or_add(newest)
        unit_of_work.operation_usage.get_or_add(
            OperationUsage(
                newest.id,
                "model",
                "fixture",
                "model-v1",
                10,
                5,
                17,
                newest.created_at,
            )
        )
        unit_of_work.commit()

    assert asyncio.run(shell.enabled_capabilities()) == ("video.trim",)
    assert asyncio.run(shell.status(UserId(7))) is None
    summary = asyncio.run(shell.status(UserId(42)))
    assert summary is not None
    assert summary.operation_id == newest.id
    assert summary.status is OperationStatus.PENDING
    assert summary.cost_microunits == 17


def test_cancel_latest_is_persisted_and_repeat_has_nothing_left(
    service: tuple[TelegramShellService, object],
) -> None:
    shell, factory = service
    item = _operation(1)
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(item)
        unit_of_work.commit()

    assert asyncio.run(shell.cancel(UserId(42))) is CancelOutcome.CANCELLED
    assert asyncio.run(shell.cancel(UserId(42))) is CancelOutcome.NOTHING_TO_CANCEL
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        restored = unit_of_work.operations.get(item.id)
    assert restored is not None and restored.status is OperationStatus.CANCELLED


def test_explicit_cancel_rejects_foreign_or_missing_and_is_idempotent(
    service: tuple[TelegramShellService, object],
) -> None:
    shell, factory = service
    item = _operation(1)
    missing = _operation(2)
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(item)
        unit_of_work.commit()

    with pytest.raises(ForbiddenError):
        asyncio.run(shell.cancel(UserId(7), item.id))
    with pytest.raises(NotFoundError):
        asyncio.run(shell.cancel(UserId(42), missing.id))

    assert asyncio.run(shell.cancel(UserId(42), item.id)) is CancelOutcome.CANCELLED
    assert asyncio.run(shell.cancel(UserId(42), item.id)) is CancelOutcome.ALREADY_FINISHED


def test_cancel_routes_durable_job_through_controller(
    service: tuple[TelegramShellService, object],
) -> None:
    _, factory = service
    parent = _operation(1)
    queued_parent = parent.transition_to(OperationStatus.QUEUED, at=NOW)
    queued_job = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=parent.id,
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=1,
        payload={"handler": "media"},
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(parent)
        unit_of_work.operations.save(queued_parent, expected_updated_at=parent.updated_at)
        unit_of_work.jobs.add(queued_job)
        unit_of_work.commit()

    class Canceller:
        def __init__(self) -> None:
            self.calls = []

        async def cancel(self, job_id: JobId) -> bool:
            self.calls.append(job_id)
            return True

    canceller = Canceller()
    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),  # type: ignore[arg-type]
        FixedClock(NOW + timedelta(hours=1)),
        CapabilityRegistry(),
        canceller,
    )
    assert asyncio.run(shell.cancel(UserId(42))) is CancelOutcome.CANCELLED
    assert canceller.calls == [queued_job.id]


def test_cancel_with_controller_falls_back_when_no_active_job(
    service: tuple[TelegramShellService, object],
) -> None:
    _, factory = service
    pending = _operation(7)
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.commit()

    class Canceller:
        async def cancel(self, job_id: JobId) -> bool:
            raise AssertionError("there is no durable job to cancel")

    shell = TelegramShellService(
        lambda: SQLiteUnitOfWork(factory),  # type: ignore[arg-type]
        FixedClock(NOW + timedelta(hours=1)),
        CapabilityRegistry(),
        Canceller(),
    )
    assert asyncio.run(shell.cancel(UserId(42))) is CancelOutcome.CANCELLED


def test_job_lookup_ignores_terminal_operation(
    service: tuple[TelegramShellService, object],
) -> None:
    shell, factory = service
    pending = _operation(8)
    cancelled = pending.transition_to(OperationStatus.CANCELLED, at=NOW)
    with SQLiteUnitOfWork(factory) as unit_of_work:  # type: ignore[arg-type]
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.operations.save(cancelled, expected_updated_at=pending.updated_at)
        unit_of_work.commit()
    assert shell._job_to_cancel(UserId(42), pending.id) is None
