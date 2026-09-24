from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.billing import BillingService
from diva.application.durable_jobs import ClaimPolicy, DurableJobService, FailureDisposition
from diva.core.capabilities import ResourceClass
from diva.core.errors import ConflictError, ValidationError
from diva.core.identifiers import JobId, OperationId, UserId
from diva.core.jobs import Job
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 16, tzinfo=UTC)
USER = UserId(42)


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def now(self) -> datetime:
        return self.value


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"10000000-0000-4000-8000-{self.value:012d}")


def setup(tmp_path: Path):
    database = tmp_path / "billing.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    clock = Clock()
    return factory, clock, BillingService(lambda: SQLiteUnitOfWork(factory), clock, Ids())


def add_operation(factory, suffix: int) -> Operation:
    operation = Operation.create(
        operation_id=OperationId(UUID(f"20000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=USER,
        capability_id="knowledge.summary",
        idempotency_key=f"billing:{suffix}",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.commit()
    return operation


def pay(service: BillingService, *, event_id: str = "event-1", stars: int = 50):
    return service.record_payment(
        provider_event_id=event_id,
        provider_charge_id=f"charge:{event_id}",
        user_id=USER,
        invoice_payload=service.invoice_payload(USER, "starter"),
        currency="XTR",
        amount_stars=stars,
    )


def test_payment_callback_is_idempotent_across_service_restart(tmp_path: Path) -> None:
    factory, clock, service = setup(tmp_path)
    first = pay(service)
    clock.value += timedelta(minutes=1)
    restarted = BillingService(lambda: SQLiteUnitOfWork(factory), clock, Ids())
    replay = pay(restarted)

    assert first.credited
    assert not replay.credited
    assert restarted.account(USER).credits_available == 100
    assert restarted.account(USER).plan_id == "pro"
    diagnostics = restarted.support_diagnostics(USER)
    assert diagnostics.payment_event_count == 1
    assert not hasattr(diagnostics, "invoice_payload")


def test_payment_rejects_tampering_and_reused_event_id(tmp_path: Path) -> None:
    _, _, service = setup(tmp_path)
    pay(service)

    with pytest.raises(ValidationError, match="does not match"):
        pay(service, event_id="event-2", stars=49)
    with pytest.raises(ConflictError, match="different data"):
        service.record_payment(
            provider_event_id="event-1",
            provider_charge_id="different-charge",
            user_id=USER,
            invoice_payload=service.invoice_payload(USER, "starter"),
            currency="XTR",
            amount_stars=50,
        )


def test_reservation_commit_and_release_are_atomic_and_idempotent(tmp_path: Path) -> None:
    factory, _, service = setup(tmp_path)
    pay(service)
    committed_operation = add_operation(factory, 1)
    released_operation = add_operation(factory, 2)

    reservation = service.reserve(USER, committed_operation.id, 30)
    assert service.reserve(USER, committed_operation.id, 30) == reservation
    service.commit(committed_operation.id)
    service.commit(committed_operation.id)
    service.reserve(USER, released_operation.id, 20)
    service.release(released_operation.id)
    service.release(released_operation.id)

    account = service.account(USER)
    assert (account.credits_available, account.credits_reserved, account.credits_spent) == (
        70,
        0,
        30,
    )


def test_failed_operation_releases_credit_during_restart_reconciliation(tmp_path: Path) -> None:
    factory, clock, service = setup(tmp_path)
    pay(service)
    operation = add_operation(factory, 1)
    service.reserve(USER, operation.id, 40)

    with SQLiteUnitOfWork(factory) as unit_of_work:
        current = unit_of_work.operations.get(operation.id)
        assert current is not None
        queued = current.transition_to(OperationStatus.QUEUED, at=clock.now())
        running = queued.transition_to(OperationStatus.RUNNING, at=clock.now())
        failed = running.transition_to(OperationStatus.FAILED, at=clock.now())
        unit_of_work.operations.save(failed, expected_updated_at=current.updated_at)
        unit_of_work.commit()

    restarted = BillingService(lambda: SQLiteUnitOfWork(factory), clock, Ids())
    report = restarted.reconcile()

    assert (report.inspected, report.released, report.committed, report.pending) == (1, 1, 0, 0)
    account = restarted.account(USER)
    assert (account.credits_available, account.credits_reserved) == (100, 0)
    assert restarted.reconcile().inspected == 0


def test_quota_and_priority_follow_the_selected_plan(tmp_path: Path) -> None:
    _, _, service = setup(tmp_path)
    usage = service.consume_quota(USER, "external_ai.monthly", "2026-09", amount=20)
    assert usage.used == 20
    with pytest.raises(ConflictError, match="quota exceeded"):
        service.consume_quota(USER, "external_ai.monthly", "2026-09")

    assert service.queue_priority(USER) == 0
    service.change_plan(USER, "pro")
    assert service.queue_priority(USER) == 50


def test_durable_failure_releases_reservation_and_plan_sets_priority(tmp_path: Path) -> None:
    factory, _, billing = setup(tmp_path)
    pay(billing)
    billing.change_plan(USER, "pro")
    jobs = DurableJobService(
        lambda: SQLiteUnitOfWork(factory),
        Clock(),
        Ids(),
        billing_lifecycle=billing,
    )
    operation = Operation.create(
        operation_id=OperationId(UUID("20000000-0000-4000-8000-000000000099")),
        owner_user_id=USER,
        capability_id="knowledge.summary",
        idempotency_key="billing:durable-failure",
        now=NOW,
    )
    job = Job.create(
        job_id=JobId(UUID("30000000-0000-4000-8000-000000000099")),
        operation_id=operation.id,
        resource_class=ResourceClass.EXTERNAL_AI,
        queue="external_ai",
        max_attempts=1,
        payload={"handler": "knowledge"},
        now=NOW,
    )
    persisted, created = jobs.enqueue_operation(operation, job)
    billing.reserve(USER, operation.id, 25)

    assert created and persisted.priority == 50
    lease = jobs.claim(
        "external_ai",
        "worker",
        ClaimPolicy(timedelta(seconds=30), 1, {ResourceClass.EXTERNAL_AI: 1}),
    )
    assert lease is not None
    assert jobs.fail(lease, RuntimeError("provider failed")) is FailureDisposition.FAILED
    account = billing.account(USER)
    assert (account.credits_available, account.credits_reserved, account.credits_spent) == (
        100,
        0,
        0,
    )
