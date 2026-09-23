from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterable, AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.application.ports.files import (
    ArtifactDelivery,
    DeliveryReceipt,
    DeliveryTarget,
    StoredObject,
)
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole, Workspace
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.infrastructure.delivery.telegram import TelegramArtifactDelivery
from diva.infrastructure.storage.filesystem import FilesystemArtifactStore

NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))
ARTIFACT_ID = ArtifactId(UUID("30000000-0000-4000-8000-000000000001"))
OWNER_ID = UserId(42)


async def chunks(*items: bytes) -> AsyncIterator[bytes]:
    for item in items:
        yield item


class MemoryStore:
    def __init__(self) -> None:
        self.items: dict[str, bytes] = {}

    async def create_workspace(self, operation_id: OperationId, owner_user_id: UserId) -> Workspace:
        return Workspace(operation_id, owner_user_id, f"workspaces/{owner_user_id}/{operation_id}")

    async def write(
        self,
        workspace: Workspace,
        object_name: str,
        source: AsyncIterable[bytes],
        *,
        max_bytes: int,
    ) -> StoredObject:
        content = b"".join([chunk async for chunk in source])
        if not content or len(content) > max_bytes:
            raise ValidationError("invalid content size")
        key = f"{workspace.storage_prefix}/artifacts/{object_name}"
        self.items[key] = content
        return StoredObject(key, len(content), hashlib.sha256(content).hexdigest())

    async def read_chunks(self, artifact: Artifact, *, chunk_size: int = 64 * 1024):
        yield self.items[artifact.storage_key]

    async def verify(self, artifact: Artifact) -> bool:
        content = self.items.get(artifact.storage_key)
        return content is not None and hashlib.sha256(content).hexdigest() == artifact.checksum

    async def delete_artifact(self, artifact: Artifact) -> None:
        self.items.pop(artifact.storage_key, None)


@pytest.fixture(params=["memory", "filesystem"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[object]:
    if request.param == "memory":
        yield MemoryStore()
    else:
        yield FilesystemArtifactStore(tmp_path / "artifacts")


def _artifact(stored: StoredObject) -> Artifact:
    return Artifact(
        ARTIFACT_ID,
        OPERATION_ID,
        OWNER_ID,
        ArtifactKind.TEXT,
        ArtifactRole.INPUT,
        stored.storage_key,
        "input.txt",
        "text/plain",
        stored.size_bytes,
        stored.checksum,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


def test_artifact_store_contract_round_trip_and_idempotent_delete(store: object) -> None:
    async def scenario() -> None:
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        stored = await store.write(workspace, str(ARTIFACT_ID), chunks(b"one", b"two"), max_bytes=6)
        item = _artifact(stored)
        assert b"".join([chunk async for chunk in store.read_chunks(item)]) == b"onetwo"
        assert await store.verify(item)
        await store.delete_artifact(item)
        await store.delete_artifact(item)
        assert not await store.verify(item)

    asyncio.run(scenario())


def test_artifact_store_contract_rejects_zero_and_oversize(store: object) -> None:
    async def scenario() -> None:
        workspace = await store.create_workspace(OPERATION_ID, OWNER_ID)
        for payload in (b"", b"too-large"):
            with pytest.raises(ValidationError):
                await store.write(workspace, "object", chunks(payload), max_bytes=3)

    asyncio.run(scenario())


@dataclass
class FakeDelivery:
    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt:
        return DeliveryReceipt(f"fake:{target.chat_id}", used_temporary_link=False)


class ValidStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def verify(self, artifact: Artifact) -> bool:
        return True

    @asynccontextmanager
    async def local_path(self, artifact: Artifact):
        yield self.path


@pytest.fixture(params=["fake", "telegram"])
def delivery(request: pytest.FixtureRequest, tmp_path: Path) -> ArtifactDelivery:
    if request.param == "fake":
        return FakeDelivery()
    path = tmp_path / "result.txt"
    path.write_text("result")
    bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
    bot.send_document.return_value = SimpleNamespace(message_id=55)
    links = SimpleNamespace(create_link=AsyncMock(return_value="https://example.test/file"))
    return TelegramArtifactDelivery(bot, ValidStore(path), links, max_upload_bytes=100)


def test_delivery_contract_returns_stable_external_receipt(delivery: ArtifactDelivery) -> None:
    item = _artifact(
        StoredObject(
            "workspaces/42/00000000-0000-4000-8000-000000000001/artifacts/item",
            6,
            hashlib.sha256(b"result").hexdigest(),
        )
    )
    receipt = asyncio.run(delivery.deliver(item, DeliveryTarget(42)))
    assert receipt.external_id
    assert not receipt.used_temporary_link
