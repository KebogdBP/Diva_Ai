from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.media_workflow import MediaWorkflow
from diva.application.ports.files import DeliveryReceipt, DeliveryTarget, IncomingContent
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.capabilities import CapabilityRegistry, ResourceClass
from diva.core.errors import ConflictError, DeliveryError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import MediaProgress
from diva.core.operations import Operation, OperationStatus
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.resource_limiter import InProcessResourceLimiter
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore
from diva.modules.audio.manifest import audio_capabilities

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 24, 10, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


class Detector:
    def detect(self, header: bytes) -> str:
        return "audio/mpeg"


class Source:
    def __init__(self, failure: BaseException | None = None) -> None:
        self.failure = failure
        self.opens = 0

    @asynccontextmanager
    async def open(self) -> AsyncIterator[IncomingContent]:
        self.opens += 1

        async def chunks() -> AsyncIterator[bytes]:
            yield b"ID3-media-result"
            if self.failure is not None:
                raise self.failure

        yield IncomingContent("result.mp3", "audio/mpeg", None, chunks())


class Delivery:
    def __init__(self, failure: BaseException | None = None) -> None:
        self.failure = failure
        self.calls = []

    async def deliver(self, artifact, target):
        self.calls.append((artifact, target))
        if self.failure is not None:
            raise self.failure
        return DeliveryReceipt("message-1", False)


def setup(tmp_path: Path, delivery: Delivery | None = None):
    database = tmp_path / "diva.sqlite3"
    connection = open_connection(database)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database)
    ids = Ids()
    intake = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        FilesystemArtifactStore(tmp_path / "artifacts"),
        Detector(),
        Clock(),
        ids,
    )
    selected_delivery = delivery or Delivery()
    workflow = MediaWorkflow(
        lambda: SQLiteUnitOfWork(factory),
        intake,
        selected_delivery,
        InProcessResourceLimiter({ResourceClass.CPU_MEDIA: 1}),
        CapabilityRegistry(audio_capabilities(enabled=True)),
        Clock(),
        ids,
    )
    policy = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"audio/mpeg"}))
    return workflow, factory, selected_delivery, policy


async def source_factory(source: Source):
    return source


def test_media_workflow_processes_delivers_and_deduplicates(tmp_path: Path) -> None:
    workflow, factory, delivery, policy = setup(tmp_path)
    first_source = Source()
    first = asyncio.run(
        workflow.execute(
            lambda _progress: source_factory(first_source),
            owner_user_id=UserId(42),
            idempotency_key="media:1",
            capability_id="audio.convert",
            target=DeliveryTarget(100),
            policy=policy,
        )
    )
    unused_source = Source(AssertionError("duplicate must not execute"))
    duplicate = asyncio.run(
        workflow.execute(
            lambda _progress: source_factory(unused_source),
            owner_user_id=UserId(42),
            idempotency_key="media:1",
            capability_id="audio.convert",
            target=DeliveryTarget(100),
            policy=policy,
        )
    )
    assert first.delivery == DeliveryReceipt("message-1", False)
    assert not first.duplicate and duplicate.duplicate
    assert duplicate.artifact == first.artifact
    assert unused_source.opens == 0
    assert len(delivery.calls) == 1
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.get(first.operation_id)
    assert operation is not None and operation.status is OperationStatus.SUCCEEDED


def test_media_workflow_persists_normalized_progress(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    delivered_progress = []

    async def external_progress(value):
        delivered_progress.append(value.fraction)

    async def reporting_source(progress):
        await progress(MediaProgress(10, 100))
        await progress(MediaProgress(50, 100))
        await progress(MediaProgress(100, 100))
        return Source()

    result = asyncio.run(
        workflow.execute(
            reporting_source,
            owner_user_id=UserId(42),
            idempotency_key="media-progress",
            capability_id="audio.convert",
            target=DeliveryTarget(100),
            policy=policy,
            progress_callback=external_progress,
        )
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        events = unit_of_work.operation_events.list_for_operation(result.operation_id)
    progress_events = [event for event in events if event.event_type == "operation.progress"]
    assert [event.data["fraction"] for event in progress_events] == [0.1, 1.0]
    assert delivered_progress == [0.1, 0.5, 1.0]


def test_media_workflow_ignores_progress_notification_failure(tmp_path: Path) -> None:
    workflow, _, delivery, policy = setup(tmp_path)

    async def reporting_source(progress):
        await progress(MediaProgress(50, 100))
        return Source()

    async def unavailable_notification(value):
        raise RuntimeError("Telegram edit failed")

    result = asyncio.run(
        workflow.execute(
            reporting_source,
            owner_user_id=UserId(42),
            idempotency_key="media-progress-failure",
            capability_id="audio.convert",
            target=DeliveryTarget(100),
            policy=policy,
            progress_callback=unavailable_notification,
        )
    )

    assert not result.duplicate
    assert len(delivery.calls) == 1


def test_media_workflow_rejects_duplicate_in_progress(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="busy",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.commit()
    with pytest.raises(ConflictError):
        asyncio.run(
            workflow.execute(
                lambda _progress: source_factory(Source()),
                owner_user_id=UserId(42),
                idempotency_key="busy",
                capability_id="audio.convert",
                target=DeliveryTarget(100),
                policy=policy,
            )
        )


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (RuntimeError("process"), OperationStatus.FAILED),
        (asyncio.CancelledError(), OperationStatus.CANCELLED),
    ],
)
def test_media_workflow_maps_processing_failure_and_cancellation(
    tmp_path: Path, failure: BaseException, status: OperationStatus
) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    with pytest.raises(type(failure)):
        asyncio.run(
            workflow.execute(
                lambda _progress: source_factory(Source(failure)),
                owner_user_id=UserId(42),
                idempotency_key="failure",
                capability_id="audio.convert",
                target=DeliveryTarget(100),
                policy=policy,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.list_for_owner(UserId(42), limit=1)[0]
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert operation.status is status
    assert artifacts == []


def test_media_workflow_discards_result_when_delivery_fails(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path, Delivery(DeliveryError("offline")))
    with pytest.raises(DeliveryError):
        asyncio.run(
            workflow.execute(
                lambda _progress: source_factory(Source()),
                owner_user_id=UserId(42),
                idempotency_key="delivery-failure",
                capability_id="audio.convert",
                target=DeliveryTarget(100),
                policy=policy,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.list_for_owner(UserId(42), limit=1)[0]
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert operation.status is OperationStatus.FAILED
    assert artifacts == []


def test_media_workflow_discards_result_when_delivery_is_cancelled(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path, Delivery(asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            workflow.execute(
                lambda _progress: source_factory(Source()),
                owner_user_id=UserId(42),
                idempotency_key="delivery-cancelled",
                capability_id="audio.convert",
                target=DeliveryTarget(100),
                policy=policy,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        operation = unit_of_work.operations.list_for_owner(UserId(42), limit=1)[0]
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert operation.status is OperationStatus.CANCELLED
    assert artifacts == []


def test_terminal_marker_tolerates_missing_or_already_terminal_operation(tmp_path: Path) -> None:
    workflow, factory, _, _ = setup(tmp_path)
    missing = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000099")),
        owner_user_id=UserId(1),
        capability_id="audio.convert",
        idempotency_key="missing",
        now=NOW,
    )
    running = missing.transition_to(OperationStatus.QUEUED, at=NOW).transition_to(
        OperationStatus.RUNNING, at=NOW
    )
    workflow._mark_terminal(running, OperationStatus.FAILED)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(missing)
        unit_of_work.operations.save(
            missing.transition_to(OperationStatus.CANCELLED, at=NOW), expected_updated_at=NOW
        )
        unit_of_work.commit()
    workflow._mark_terminal(running, OperationStatus.FAILED)


def test_execute_existing_returns_persisted_success_without_reprocessing(tmp_path: Path) -> None:
    workflow, _, _, policy = setup(tmp_path)
    first = asyncio.run(
        workflow.execute(
            lambda _progress: source_factory(Source()),
            owner_user_id=UserId(42),
            idempotency_key="existing-success",
            capability_id="audio.convert",
            target=DeliveryTarget(100),
            policy=policy,
        )
    )

    async def must_not_run(progress):
        raise AssertionError("successful operation must reuse its artifact")

    duplicate = asyncio.run(
        workflow.execute_existing(
            must_not_run,
            operation_id=first.operation_id,
            owner_user_id=UserId(42),
            target=DeliveryTarget(100),
            policy=policy,
        )
    )
    assert duplicate.duplicate
    assert duplicate.artifact == first.artifact


def test_execute_duplicate_success_requires_persisted_result(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000079")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="successful-without-result",
        now=NOW,
    )
    succeeded = (
        pending.transition_to(OperationStatus.QUEUED, at=NOW)
        .transition_to(OperationStatus.RUNNING, at=NOW)
        .transition_to(OperationStatus.DELIVERING, at=NOW)
        .transition_to(OperationStatus.SUCCEEDED, at=NOW)
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.operations.save(succeeded, expected_updated_at=pending.updated_at)
        unit_of_work.commit()

    with pytest.raises(ConflictError, match="already being processed"):
        asyncio.run(
            workflow.execute(
                lambda _progress: source_factory(Source()),
                owner_user_id=UserId(42),
                idempotency_key=pending.idempotency_key,
                capability_id="audio.convert",
                target=DeliveryTarget(100),
                policy=policy,
            )
        )


def test_existing_artifact_ignores_non_delivery_state(tmp_path: Path) -> None:
    workflow, _, _, _ = setup(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000078")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="pending-artifact-lookup",
        now=NOW,
    )
    assert workflow._existing_artifact(pending) is None


def test_execute_existing_rejects_missing_unclaimed_wrong_owner_and_missing_result(
    tmp_path: Path,
) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    missing_id = OperationId(UUID("00000000-0000-4000-8000-999999999999"))

    async def content(progress):
        return Source()

    with pytest.raises(ConflictError, match="does not exist"):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=missing_id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )

    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000090")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="pending-existing",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.commit()
    with pytest.raises(ConflictError, match="not claimed"):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=pending.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )

    queued = pending.transition_to(OperationStatus.QUEUED, at=NOW)
    running = queued.transition_to(OperationStatus.RUNNING, at=NOW)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.save(running, expected_updated_at=pending.updated_at)
        unit_of_work.commit()
    with pytest.raises(ConflictError, match="another user"):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=pending.id,
                owner_user_id=UserId(99),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )

    succeeded = running.transition_to(OperationStatus.SUCCEEDED, at=NOW)
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.save(succeeded, expected_updated_at=running.updated_at)
        unit_of_work.commit()
    with pytest.raises(ConflictError, match="no result"):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=pending.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )


def add_delivering_operation(factory, *, suffix: int = 80, with_artifact: bool = True):
    pending = Operation.create(
        operation_id=OperationId(UUID(f"00000000-0000-4000-8000-{suffix:012d}")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key=f"delivering:{suffix}",
        now=NOW,
    )
    delivering = (
        pending.transition_to(OperationStatus.QUEUED, at=NOW)
        .transition_to(OperationStatus.RUNNING, at=NOW)
        .transition_to(OperationStatus.DELIVERING, at=NOW)
    )
    result = Artifact(
        ArtifactId(UUID(f"30000000-0000-4000-8000-{suffix:012d}")),
        pending.id,
        UserId(42),
        ArtifactKind.AUDIO,
        ArtifactRole.RESULT,
        f"workspaces/42/{pending.id}/artifacts/result.mp3",
        "result.mp3",
        "audio/mpeg",
        10,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.operations.save(delivering, expected_updated_at=pending.updated_at)
        if with_artifact:
            unit_of_work.artifacts.add(result)
        unit_of_work.commit()
    return delivering, result


def test_execute_existing_resumes_delivery_without_reprocessing(tmp_path: Path) -> None:
    workflow, factory, delivery, policy = setup(tmp_path)
    operation, result = add_delivering_operation(factory)

    async def must_not_run(progress):
        raise AssertionError("delivery recovery must not process media again")

    recovered = asyncio.run(
        workflow.execute_existing(
            must_not_run,
            operation_id=operation.id,
            owner_user_id=UserId(42),
            target=DeliveryTarget(100),
            policy=policy,
        )
    )
    assert recovered.artifact == result
    assert delivery.calls[0][0] == result
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(operation.id)
    assert stored is not None and stored.status is OperationStatus.SUCCEEDED


def test_execute_existing_requires_result_for_delivery_recovery(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    operation, _ = add_delivering_operation(factory, with_artifact=False)

    async def content(progress):
        return Source()

    with pytest.raises(ConflictError, match="no result"):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=operation.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (DeliveryError("offline"), OperationStatus.FAILED),
        (asyncio.CancelledError(), OperationStatus.CANCELLED),
    ],
)
def test_execute_existing_delivery_recovery_handles_failure_and_cancel(
    tmp_path: Path,
    failure: BaseException,
    status: OperationStatus,
) -> None:
    workflow, factory, _, policy = setup(tmp_path, Delivery(failure))
    operation, _ = add_delivering_operation(factory)

    async def content(progress):
        return Source()

    with pytest.raises(type(failure)):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=operation.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(operation.id)
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert stored is not None and stored.status is status
    assert artifacts == []


def test_durable_delivery_failure_preserves_result_for_retry(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path, Delivery(DeliveryError("offline")))
    operation, result = add_delivering_operation(factory)

    async def content(progress):
        raise AssertionError("delivery retry must not process media")

    with pytest.raises(DeliveryError):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=operation.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
                defer_failure_terminal=True,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(operation.id)
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert stored is not None and stored.status is OperationStatus.DELIVERING
    assert artifacts == [result]


def test_durable_cancel_defers_terminal_state_to_job_controller(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path, Delivery(asyncio.CancelledError()))
    operation, _ = add_delivering_operation(factory)

    async def content(progress):
        return Source()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            workflow.execute_existing(
                content,
                operation_id=operation.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
                defer_failure_terminal=True,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(operation.id)
        artifacts = unit_of_work.artifacts.list_for_operation(operation.id)
    assert stored is not None and stored.status is OperationStatus.DELIVERING
    assert artifacts == []


def test_durable_running_failure_keeps_operation_claimed_for_retry(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000077")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="durable-running-failure",
        now=NOW,
    )
    running = pending.transition_to(OperationStatus.QUEUED, at=NOW).transition_to(
        OperationStatus.RUNNING, at=NOW
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.operations.save(running, expected_updated_at=pending.updated_at)
        unit_of_work.commit()

    async def failed_source(progress):
        raise DeliveryError("source unavailable")

    with pytest.raises(DeliveryError):
        asyncio.run(
            workflow.execute_existing(
                failed_source,
                operation_id=running.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
                defer_failure_terminal=True,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(running.id)
    assert stored is not None and stored.status is OperationStatus.RUNNING


def test_durable_running_cancel_defers_terminal_state_to_job_controller(tmp_path: Path) -> None:
    workflow, factory, _, policy = setup(tmp_path)
    pending = Operation.create(
        operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000076")),
        owner_user_id=UserId(42),
        capability_id="audio.convert",
        idempotency_key="durable-running-cancel",
        now=NOW,
    )
    running = pending.transition_to(OperationStatus.QUEUED, at=NOW).transition_to(
        OperationStatus.RUNNING, at=NOW
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(pending)
        unit_of_work.operations.save(running, expected_updated_at=pending.updated_at)
        unit_of_work.commit()

    async def cancelled_source(progress):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            workflow.execute_existing(
                cancelled_source,
                operation_id=running.id,
                owner_user_id=UserId(42),
                target=DeliveryTarget(100),
                policy=policy,
                defer_failure_terminal=True,
            )
        )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        stored = unit_of_work.operations.get(running.id)
    assert stored is not None and stored.status is OperationStatus.RUNNING
