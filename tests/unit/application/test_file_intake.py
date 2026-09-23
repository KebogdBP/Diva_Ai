from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from diva.application.file_intake import FileIntakeService, IntakePolicy
from diva.application.ports.files import IncomingContent
from diva.core.artifacts import ArtifactKind
from diva.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TemporaryUnavailableError,
    ValidationError,
)
from diva.core.identifiers import OperationId, UserId
from diva.core.operations import Operation
from diva.infrastructure.database.connection import connection_factory, open_connection
from diva.infrastructure.database.migrations import migrate
from diva.infrastructure.database.unit_of_work import SQLiteUnitOfWork
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore

PROJECT_ROOT = Path(__file__).parents[3]
MIGRATIONS_DIR = PROJECT_ROOT / "migrations" / "versions"
NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))


@dataclass(frozen=True)
class FixedClock:
    def now(self) -> datetime:
        return NOW


@dataclass(frozen=True)
class FixedDetector:
    mime_type: str

    def detect(self, header: bytes) -> str:
        return self.mime_type


class FakeSource:
    def __init__(
        self,
        *chunks: bytes,
        filename: str = "input.bin",
        mime_type: str | None = None,
        size: int | None = None,
        failure: Exception | None = None,
    ) -> None:
        self._chunks = chunks
        self._filename = filename
        self._mime_type = mime_type
        self._size = size
        self._failure = failure

    @asynccontextmanager
    async def open(self) -> AsyncIterator[IncomingContent]:
        async def stream() -> AsyncIterator[bytes]:
            for chunk in self._chunks:
                yield chunk
            if self._failure is not None:
                raise self._failure

        yield IncomingContent(self._filename, self._mime_type, self._size, stream())


class LowDiskStore(FilesystemArtifactStore):
    async def available_bytes(self) -> int:
        return 5


def setup_service(
    tmp_path: Path,
    *,
    mime_type: str = "video/mp4",
    store: FilesystemArtifactStore | None = None,
) -> tuple[FileIntakeService, Any, FilesystemArtifactStore]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    database_path = tmp_path / "diva.sqlite3"
    connection = open_connection(database_path)
    migrate(connection, MIGRATIONS_DIR, applied_at=NOW)
    connection.close()
    factory = connection_factory(database_path)
    selected_store = store or FilesystemArtifactStore(tmp_path / "artifacts")
    service = FileIntakeService(
        lambda: SQLiteUnitOfWork(factory),
        selected_store,
        FixedDetector(mime_type),
        FixedClock(),
        lambda: UUID("30000000-0000-4000-8000-000000000001"),
    )
    return service, factory, selected_store


def add_operation(factory: Any, *, owner: UserId = UserId(42)) -> None:
    operation = Operation.create(
        operation_id=OPERATION_ID,
        owner_user_id=owner,
        capability_id="file.intake",
        idempotency_key="telegram:1",
        now=NOW,
    )
    with SQLiteUnitOfWork(factory) as unit_of_work:
        unit_of_work.operations.get_or_add(operation)
        unit_of_work.commit()


def policy(*mime_types: str, max_bytes: int = 100, minimum_free: int = 0) -> IntakePolicy:
    return IntakePolicy(max_bytes, minimum_free, timedelta(hours=1), frozenset(mime_types))


@pytest.mark.parametrize(
    ("mime_type", "kind"),
    [
        ("video/mp4", ArtifactKind.VIDEO),
        ("audio/mpeg", ArtifactKind.AUDIO),
        ("image/png", ArtifactKind.IMAGE),
        ("text/plain", ArtifactKind.TEXT),
        ("application/pdf", ArtifactKind.DOCUMENT),
        ("model/example", ArtifactKind.BINARY),
    ],
)
def test_ingest_persists_streamed_artifact_with_detected_kind(
    tmp_path: Path,
    mime_type: str,
    kind: ArtifactKind,
) -> None:
    service, factory, store = setup_service(tmp_path, mime_type=mime_type)
    add_operation(factory)

    item = asyncio.run(
        service.ingest(
            FakeSource(b"first", b"second", filename="safe.bin", mime_type=mime_type, size=11),
            operation_id=OPERATION_ID,
            owner_user_id=UserId(42),
            policy=policy(mime_type),
        )
    )

    assert item.kind is kind
    assert item.size_bytes == 11
    assert item.metadata["declared_mime_type"] == mime_type
    assert asyncio.run(store.verify(item))
    with SQLiteUnitOfWork(factory) as restarted:
        assert restarted.artifacts.get(item.id) == item


@pytest.mark.parametrize(
    "bad_policy",
    [
        lambda: IntakePolicy(0, 0, timedelta(hours=1), frozenset({"text/plain"})),
        lambda: IntakePolicy(1, -1, timedelta(hours=1), frozenset({"text/plain"})),
        lambda: IntakePolicy(1, 0, timedelta(0), frozenset({"text/plain"})),
        lambda: IntakePolicy(1, 0, timedelta(hours=1), frozenset()),
    ],
)
def test_policy_rejects_invalid_limits(bad_policy: Any) -> None:
    with pytest.raises(ValidationError):
        bad_policy()


def test_ingest_enforces_operation_existence_and_ownership(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    source = FakeSource(b"1234ftypdata")

    with pytest.raises(NotFoundError):
        asyncio.run(
            service.ingest(
                source,
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )
    add_operation(factory, owner=UserId(7))
    with pytest.raises(ForbiddenError):
        asyncio.run(
            service.ingest(
                source,
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )


@pytest.mark.parametrize("declared_size", [0, -1, True, 101])
def test_ingest_rejects_invalid_or_oversized_declared_size(
    tmp_path: Path,
    declared_size: int,
) -> None:
    service, factory, _ = setup_service(tmp_path)
    add_operation(factory)
    with pytest.raises(ValidationError):
        asyncio.run(
            service.ingest(
                FakeSource(b"data", size=declared_size),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )


def test_ingest_rejects_empty_mime_mismatch_and_disallowed_content(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path, mime_type="video/mp4")
    add_operation(factory)
    scenarios = [
        FakeSource(),
        FakeSource(b"data", mime_type="audio/mpeg"),
        FakeSource(b"data", mime_type="video/mp4; charset=binary"),
    ]
    policies = [policy("video/mp4"), policy("video/mp4"), policy("audio/mpeg")]
    for source, selected_policy in zip(scenarios, policies, strict=True):
        with pytest.raises(ValidationError):
            asyncio.run(
                service.ingest(
                    source,
                    operation_id=OPERATION_ID,
                    owner_user_id=UserId(42),
                    policy=selected_policy,
                )
            )


def test_ingest_accepts_declared_mime_parameters(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path, mime_type="text/plain")
    add_operation(factory)
    item = asyncio.run(
        service.ingest(
            FakeSource(b"text", mime_type=" Text/Plain; charset=utf-8 "),
            operation_id=OPERATION_ID,
            owner_user_id=UserId(42),
            policy=policy("text/plain"),
        )
    )
    assert item.mime_type == "text/plain"


def test_sniffing_preserves_chunks_after_header(tmp_path: Path) -> None:
    service, factory, store = setup_service(tmp_path, mime_type="text/plain")
    add_operation(factory)
    item = asyncio.run(
        service.ingest(
            FakeSource(b"1234567890abcdef", b"tail", mime_type="text/plain", size=20),
            operation_id=OPERATION_ID,
            owner_user_id=UserId(42),
            policy=policy("text/plain"),
        )
    )
    assert item.size_bytes == 20

    async def read_all() -> bytes:
        return b"".join([chunk async for chunk in store.read_chunks(item)])

    assert asyncio.run(read_all()) == b"1234567890abcdef" + b"tail"


@pytest.mark.parametrize("declared", ["application/octet-stream", "image/jpg"])
def test_ingest_accepts_generic_or_canonical_mime_alias(
    tmp_path: Path,
    declared: str,
) -> None:
    service, factory, _ = setup_service(tmp_path, mime_type="image/jpeg")
    add_operation(factory)
    item = asyncio.run(
        service.ingest(
            FakeSource(b"", b"image", mime_type=declared),
            operation_id=OPERATION_ID,
            owner_user_id=UserId(42),
            policy=policy("image/jpeg"),
        )
    )
    assert item.mime_type == "image/jpeg"


@pytest.mark.parametrize("filename", ["", "../bad", "bad/name", "bad\nname"])
def test_ingest_rejects_unsafe_filename_before_creating_workspace(
    tmp_path: Path,
    filename: str,
) -> None:
    service, factory, _ = setup_service(tmp_path)
    add_operation(factory)
    with pytest.raises(ValidationError, match="filename"):
        asyncio.run(
            service.ingest(
                FakeSource(b"data", filename=filename),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )
    assert not (tmp_path / "artifacts" / "workspaces").exists()


def test_insufficient_disk_and_stream_failure_leave_no_workspace(tmp_path: Path) -> None:
    low_store = LowDiskStore(tmp_path / "low")
    service, factory, _ = setup_service(tmp_path, store=low_store)
    add_operation(factory)
    with pytest.raises(TemporaryUnavailableError, match="disk"):
        asyncio.run(
            service.ingest(
                FakeSource(b"data", size=4),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4", minimum_free=2),
            )
        )

    normal_service, second_factory, _ = setup_service(tmp_path / "second")
    add_operation(second_factory)
    with pytest.raises(TemporaryUnavailableError, match="interrupted"):
        asyncio.run(
            normal_service.ingest(
                FakeSource(b"data", failure=TemporaryUnavailableError("interrupted")),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )
    workspaces = tmp_path / "second" / "artifacts" / "workspaces"
    assert not workspaces.exists() or list(workspaces.iterdir()) == []


def test_streamed_oversize_cleans_workspace(tmp_path: Path) -> None:
    service, factory, _ = setup_service(tmp_path)
    add_operation(factory)
    with pytest.raises(ValidationError, match="while streaming"):
        asyncio.run(
            service.ingest(
                FakeSource(b"123", b"456"),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4", max_bytes=5),
            )
        )
    workspace = tmp_path / "artifacts" / "workspaces" / "42" / str(OPERATION_ID)
    assert not workspace.exists()


def test_persistence_failure_discards_written_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, factory, _ = setup_service(tmp_path)
    add_operation(factory)

    def fail_persistence(item: object) -> None:
        raise TemporaryUnavailableError("database unavailable")

    monkeypatch.setattr(service, "_persist", fail_persistence)
    with pytest.raises(TemporaryUnavailableError, match="database"):
        asyncio.run(
            service.ingest(
                FakeSource(b"data"),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )
    workspace = tmp_path / "artifacts" / "workspaces" / "42" / str(OPERATION_ID)
    assert not workspace.exists()


def test_existing_artifact_blocks_second_direct_intake_and_can_be_discarded(tmp_path: Path) -> None:
    service, factory, store = setup_service(tmp_path)
    add_operation(factory)
    item = asyncio.run(
        service.ingest(
            FakeSource(b"data"),
            operation_id=OPERATION_ID,
            owner_user_id=UserId(42),
            policy=policy("video/mp4"),
        )
    )

    with pytest.raises(ConflictError, match="already has"):
        asyncio.run(
            service.ingest(
                FakeSource(b"other"),
                operation_id=OPERATION_ID,
                owner_user_id=UserId(42),
                policy=policy("video/mp4"),
            )
        )
    asyncio.run(service.discard(item))
    assert not asyncio.run(store.verify(item))
    with SQLiteUnitOfWork(factory) as unit_of_work:
        assert unit_of_work.artifacts.get(item.id) is None
