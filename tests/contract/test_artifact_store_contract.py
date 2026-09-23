from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import ConflictError, NotFoundError, ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore

NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))
ARTIFACT_ID = ArtifactId(UUID("30000000-0000-4000-8000-000000000001"))
OWNER_ID = UserId(42)


async def chunks(*items: bytes) -> object:
    for item in items:
        yield item


def artifact_for(stored: object) -> Artifact:
    return Artifact(
        ARTIFACT_ID,
        OPERATION_ID,
        OWNER_ID,
        ArtifactKind.TEXT,
        ArtifactRole.INPUT,
        stored.storage_key,  # type: ignore[attr-defined]
        "input.txt",
        "text/plain",
        stored.size_bytes,  # type: ignore[attr-defined]
        stored.checksum,  # type: ignore[attr-defined]
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


def test_stream_write_read_verify_local_path_and_delete(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = FilesystemArtifactStore(tmp_path / "artifacts")
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        stored = await store.write(
            workspace,
            str(ARTIFACT_ID),
            chunks(b"hello ", b"", b"world"),  # type: ignore[arg-type]
            max_bytes=11,
        )
        artifact = artifact_for(stored)

        assert stored.size_bytes == 11
        assert stored.checksum == "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"
        assert (
            b"".join([chunk async for chunk in store.read_chunks(artifact, chunk_size=3)])
            == b"hello world"
        )
        assert await store.verify(artifact)
        async with store.local_path(artifact) as path:
            assert path.read_bytes() == b"hello world"

        await store.delete_artifact(artifact)
        assert not await store.verify(artifact)
        await store.delete_artifact(artifact)

    asyncio.run(scenario())


@pytest.mark.parametrize("payload", [b"", b"toolong"])
def test_write_rejects_empty_or_oversized_and_removes_partial(
    tmp_path: Path,
    payload: bytes,
) -> None:
    async def scenario() -> None:
        store = FilesystemArtifactStore(tmp_path / "artifacts")
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        with pytest.raises(ValidationError):
            await store.write(workspace, "object", chunks(payload), max_bytes=3)  # type: ignore[arg-type]
        directory = tmp_path / "artifacts" / workspace.storage_prefix / "artifacts"
        assert list(directory.iterdir()) == []

    asyncio.run(scenario())


def test_write_rejects_invalid_limits_names_chunks_and_duplicates(tmp_path: Path) -> None:
    async def invalid_chunks() -> object:
        yield "not-bytes"

    async def scenario() -> None:
        store = FilesystemArtifactStore(tmp_path / "artifacts")
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        for name in ("", "../bad", "bad/name", "."):
            with pytest.raises(ValidationError):
                await store.write(workspace, name, chunks(b"x"), max_bytes=1)  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="positive"):
            await store.write(workspace, "object", chunks(b"x"), max_bytes=0)  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="must be bytes"):
            await store.write(workspace, "object", invalid_chunks(), max_bytes=10)  # type: ignore[arg-type]

        await store.write(workspace, "object", chunks(b"x"), max_bytes=1)  # type: ignore[arg-type]
        with pytest.raises(ConflictError):
            await store.write(workspace, "object", chunks(b"x"), max_bytes=1)  # type: ignore[arg-type]

    asyncio.run(scenario())


def test_read_and_path_enforce_ownership_and_missing_content(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = FilesystemArtifactStore(tmp_path / "artifacts")
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        stored = await store.write(workspace, str(ARTIFACT_ID), chunks(b"ok"), max_bytes=2)  # type: ignore[arg-type]
        item = artifact_for(stored)
        foreign = Artifact(
            item.id,
            item.operation_id,
            UserId(7),
            item.kind,
            item.role,
            item.storage_key,
            item.filename,
            item.mime_type,
            item.size_bytes,
            item.checksum,
            item.created_at,
            item.expires_at,
            {},
        )
        with pytest.raises(ValidationError, match="ownership"):
            await store.verify(foreign)
        with pytest.raises(ValidationError, match="positive"):
            _ = [chunk async for chunk in store.read_chunks(item, chunk_size=0)]
        await store.delete_artifact(item)
        with pytest.raises(NotFoundError):
            _ = [chunk async for chunk in store.read_chunks(item)]
        with pytest.raises(NotFoundError):
            async with store.local_path(item):
                pass

    asyncio.run(scenario())


def test_workspace_cleanup_is_scoped_and_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = FilesystemArtifactStore(tmp_path / "artifacts")
        first = await store.create_workspace(OPERATION_ID, OWNER_ID)
        second = await store.create_workspace(
            OperationId(UUID("00000000-0000-4000-8000-000000000002")),
            OWNER_ID,
        )
        await store.write(first, "first", chunks(b"1"), max_bytes=1)  # type: ignore[arg-type]
        await store.write(second, "second", chunks(b"2"), max_bytes=1)  # type: ignore[arg-type]

        await store.delete_workspace(first)
        await store.delete_workspace(first)

        root = tmp_path / "artifacts"
        assert not (root / first.storage_prefix).exists()
        assert (root / second.storage_prefix).exists()
        assert await store.available_bytes() > 0

    asyncio.run(scenario())
