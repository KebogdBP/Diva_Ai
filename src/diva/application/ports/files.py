"""Ports for streamed file intake, storage and delivery."""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from diva.core.artifacts import Artifact, Workspace
from diva.core.identifiers import OperationId, UserId


@dataclass(frozen=True, slots=True)
class IncomingContent:
    filename: str
    declared_mime_type: str | None
    declared_size_bytes: int | None
    chunks: AsyncIterator[bytes]


class ContentSource(Protocol):
    def open(self) -> AbstractAsyncContextManager[IncomingContent]: ...


@dataclass(frozen=True, slots=True)
class StoredObject:
    storage_key: str
    size_bytes: int
    checksum: str


class MimeDetector(Protocol):
    def detect(self, header: bytes) -> str: ...


class ArtifactStore(Protocol):
    async def create_workspace(
        self,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> Workspace: ...

    async def available_bytes(self) -> int: ...

    async def write(
        self,
        workspace: Workspace,
        object_name: str,
        chunks: AsyncIterable[bytes],
        *,
        max_bytes: int,
    ) -> StoredObject: ...

    def read_chunks(
        self, artifact: Artifact, *, chunk_size: int = 64 * 1024
    ) -> AsyncIterator[bytes]: ...

    async def verify(self, artifact: Artifact) -> bool: ...

    async def delete_artifact(self, artifact: Artifact) -> None: ...

    async def delete_workspace(self, workspace: Workspace) -> None: ...

    def local_path(self, artifact: Artifact) -> AbstractAsyncContextManager[Path]: ...


@dataclass(frozen=True, slots=True)
class DeliveryTarget:
    chat_id: int


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    external_id: str
    used_temporary_link: bool


class ArtifactDelivery(Protocol):
    async def deliver(self, artifact: Artifact, target: DeliveryTarget) -> DeliveryReceipt: ...


class TemporaryLinkProvider(Protocol):
    async def create_link(self, artifact: Artifact) -> str: ...


class TemporaryLinkVerifier(Protocol):
    def verify(self, artifact: Artifact, *, expires: int, signature: str) -> bool: ...
