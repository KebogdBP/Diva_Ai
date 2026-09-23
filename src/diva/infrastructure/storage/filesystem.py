"""Private, streamed filesystem ArtifactStore implementation."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import BinaryIO

from diva.application.ports.files import StoredObject
from diva.core.artifacts import Artifact, Workspace
from diva.core.errors import (
    ConflictError,
    NotFoundError,
    TemporaryUnavailableError,
    ValidationError,
)
from diva.core.identifiers import OperationId, UserId


class FilesystemArtifactStore:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    async def initialize(self) -> None:
        await asyncio.to_thread(self._root.mkdir, parents=True, exist_ok=True, mode=0o700)

    async def create_workspace(
        self,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> Workspace:
        workspace = Workspace(
            operation_id,
            owner_user_id,
            f"workspaces/{owner_user_id}/{operation_id}",
        )
        path = self._resolve_key(workspace.storage_prefix)
        await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True, mode=0o700)
        return workspace

    async def available_bytes(self) -> int:
        await self.initialize()
        usage = await asyncio.to_thread(shutil.disk_usage, self._root)
        return usage.free

    async def write(
        self,
        workspace: Workspace,
        object_name: str,
        chunks: AsyncIterable[bytes],
        *,
        max_bytes: int,
    ) -> StoredObject:
        if max_bytes <= 0:
            raise ValidationError("file size limit must be positive")
        if (
            not object_name
            or "/" in object_name
            or "\\" in object_name
            or object_name in {".", ".."}
        ):
            raise ValidationError("storage object name must be a plain filename")
        directory = self._resolve_key(f"{workspace.storage_prefix}/artifacts")
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True, mode=0o700)
        final_path = directory / object_name
        partial_path = directory / f".{object_name}.part"
        if final_path.exists() or partial_path.exists():
            raise ConflictError("artifact content already exists")

        handle: BinaryIO | None = None
        size = 0
        digest = hashlib.sha256()
        try:
            handle = await asyncio.to_thread(partial_path.open, "xb")
            await asyncio.to_thread(os.chmod, partial_path, 0o600)
            async for chunk in chunks:
                if not isinstance(chunk, bytes):
                    raise ValidationError("content chunks must be bytes")
                if not chunk:
                    continue
                size += len(chunk)
                if size > max_bytes:
                    raise ValidationError("file exceeds size limit while streaming")
                digest.update(chunk)
                await asyncio.to_thread(handle.write, chunk)
            if size == 0:
                raise ValidationError("incoming file is empty")
            await asyncio.to_thread(_flush_and_sync, handle)
            await asyncio.to_thread(handle.close)
            handle = None
            await asyncio.to_thread(os.link, partial_path, final_path)
            await asyncio.to_thread(partial_path.unlink)
        except (ValidationError, ConflictError):
            raise
        except FileExistsError as error:
            raise ConflictError("artifact content already exists") from error
        except OSError as error:
            raise TemporaryUnavailableError("artifact storage write failed") from error
        finally:
            if handle is not None:
                await asyncio.to_thread(handle.close)
            if partial_path.exists():
                await asyncio.to_thread(partial_path.unlink, missing_ok=True)

        storage_key = final_path.relative_to(self._root).as_posix()
        return StoredObject(storage_key, size, digest.hexdigest())

    async def read_chunks(
        self,
        artifact: Artifact,
        *,
        chunk_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        if chunk_size <= 0:
            raise ValidationError("read chunk size must be positive")
        path = self._artifact_path(artifact)
        try:
            handle = await asyncio.to_thread(path.open, "rb")
        except FileNotFoundError as error:
            raise NotFoundError("artifact content does not exist") from error
        try:
            while chunk := await asyncio.to_thread(handle.read, chunk_size):
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    async def verify(self, artifact: Artifact) -> bool:
        path = self._artifact_path(artifact)
        try:
            actual_size, actual_checksum = await asyncio.to_thread(_measure, path)
        except FileNotFoundError:
            return False
        return actual_size == artifact.size_bytes and actual_checksum == artifact.checksum

    async def delete_artifact(self, artifact: Artifact) -> None:
        path = self._artifact_path(artifact)
        await asyncio.to_thread(path.unlink, missing_ok=True)
        await asyncio.to_thread(self._remove_empty_parents, path.parent)

    async def delete_workspace(self, workspace: Workspace) -> None:
        path = self._resolve_key(workspace.storage_prefix)
        workspace_root = self._root / "workspaces"
        if path == workspace_root or not path.is_relative_to(workspace_root):
            raise ValidationError("workspace path escapes storage root")
        if path.exists():
            await asyncio.to_thread(shutil.rmtree, path)
        await asyncio.to_thread(self._remove_empty_parents, path.parent)

    @asynccontextmanager
    async def local_path(self, artifact: Artifact) -> AsyncIterator[Path]:
        path = self._artifact_path(artifact)
        if not path.is_file():
            raise NotFoundError("artifact content does not exist")
        yield path

    def _artifact_path(self, artifact: Artifact) -> Path:
        expected_prefix = f"workspaces/{artifact.owner_user_id}/{artifact.operation_id}/artifacts/"
        if not artifact.storage_key.startswith(expected_prefix):
            raise ValidationError("artifact storage key does not match ownership")
        return self._resolve_key(artifact.storage_key)

    def _resolve_key(self, storage_key: str) -> Path:
        candidate = (self._root / storage_key).resolve()
        if candidate == self._root or not candidate.is_relative_to(self._root):
            raise ValidationError("storage key escapes storage root")
        return candidate

    def _remove_empty_parents(self, start: Path) -> None:
        workspaces_root = self._root / "workspaces"
        current = start
        while current != workspaces_root and current.is_relative_to(workspaces_root):
            try:
                current.rmdir()
            except OSError:
                return
            current = current.parent


def _flush_and_sync(handle: BinaryIO) -> None:
    handle.flush()
    os.fsync(handle.fileno())


def _measure(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(64 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()
