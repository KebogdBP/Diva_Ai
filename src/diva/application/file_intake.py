"""File intake orchestration independent from HTTP, Telegram and filesystem SDKs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta

from diva.application.ports.files import ArtifactStore, ContentSource, MimeDetector
from diva.application.ports.transactions import UnitOfWork
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole, Workspace
from diva.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TemporaryUnavailableError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId, UuidFactory
from diva.core.time import Clock

type UnitOfWorkFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class IntakePolicy:
    max_bytes: int
    minimum_free_bytes: int
    ttl: timedelta
    allowed_mime_types: frozenset[str]

    def __post_init__(self) -> None:
        if self.max_bytes <= 0:
            raise ValidationError("file size limit must be positive")
        if self.minimum_free_bytes < 0:
            raise ValidationError("minimum free disk bytes must not be negative")
        if self.ttl <= timedelta(0):
            raise ValidationError("artifact TTL must be positive")
        if not self.allowed_mime_types:
            raise ValidationError("at least one MIME type must be allowed")


class FileIntakeService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        store: ArtifactStore,
        detector: MimeDetector,
        clock: Clock,
        uuid_factory: UuidFactory,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._store = store
        self._detector = detector
        self._clock = clock
        self._uuid_factory = uuid_factory

    async def ingest(
        self,
        source: ContentSource,
        *,
        operation_id: OperationId,
        owner_user_id: UserId,
        policy: IntakePolicy,
        role: ArtifactRole = ArtifactRole.INPUT,
    ) -> Artifact:
        self._require_owned_operation(operation_id, owner_user_id)
        artifact_id = ArtifactId.new(self._uuid_factory)
        workspace: Workspace | None = None
        artifact: Artifact | None = None
        try:
            async with source.open() as incoming:
                self._validate_declared_size(incoming.declared_size_bytes, policy.max_bytes)
                self._validate_filename(incoming.filename)
                required_bytes = incoming.declared_size_bytes or policy.max_bytes
                if await self._store.available_bytes() < policy.minimum_free_bytes + required_bytes:
                    raise TemporaryUnavailableError("insufficient free disk space")

                first_chunk = await _sniff_header(incoming.chunks)
                if first_chunk is None:
                    raise ValidationError("incoming file is empty")
                detected_mime = self._detector.detect(first_chunk)
                self._validate_mime(
                    detected_mime,
                    incoming.declared_mime_type,
                    policy.allowed_mime_types,
                )
                workspace = await self._store.create_workspace(operation_id, owner_user_id)
                stored = await self._store.write(
                    workspace,
                    str(artifact_id),
                    _prepend(first_chunk, incoming.chunks),
                    max_bytes=policy.max_bytes,
                )
                now = self._clock.now()
                artifact = Artifact(
                    id=artifact_id,
                    operation_id=operation_id,
                    owner_user_id=owner_user_id,
                    kind=_kind_for_mime(detected_mime),
                    role=role,
                    storage_key=stored.storage_key,
                    filename=incoming.filename,
                    mime_type=detected_mime,
                    size_bytes=stored.size_bytes,
                    checksum=stored.checksum,
                    created_at=now,
                    expires_at=now + policy.ttl,
                    metadata={
                        "declared_mime_type": incoming.declared_mime_type or "",
                    },
                )
                self._persist(artifact)
                return artifact
        except BaseException:
            if artifact is not None:
                await self.discard(artifact)
            elif workspace is not None:
                await self._store.delete_workspace(workspace)
            raise

    async def discard(self, artifact: Artifact) -> None:
        await self._store.delete_artifact(artifact)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.artifacts.delete(artifact.id, artifact.owner_user_id)
            unit_of_work.commit()

    def _require_owned_operation(
        self,
        operation_id: OperationId,
        owner_user_id: UserId,
    ) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            operation = unit_of_work.operations.get(operation_id)
            artifacts = unit_of_work.artifacts.list_for_operation(operation_id)
        if operation is None:
            raise NotFoundError("operation does not exist")
        if operation.owner_user_id != owner_user_id:
            raise ForbiddenError("operation belongs to another user")
        if artifacts:
            raise ConflictError("operation already has persisted artifacts")

    def _persist(self, artifact: Artifact) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.artifacts.add(artifact)
            unit_of_work.commit()

    @staticmethod
    def _validate_declared_size(size_bytes: int | None, max_bytes: int) -> None:
        if size_bytes is None:
            return
        if isinstance(size_bytes, bool) or size_bytes <= 0:
            raise ValidationError("declared file size must be positive")
        if size_bytes > max_bytes:
            raise ValidationError("declared file exceeds size limit")

    @staticmethod
    def _validate_mime(
        detected: str,
        declared: str | None,
        allowed: frozenset[str],
    ) -> None:
        if detected not in allowed:
            raise ValidationError(f"detected MIME type is not allowed: {detected}")
        if declared is None:
            return
        normalized_declared = declared.partition(";")[0].strip().lower()
        normalized_declared = {
            "application/ogg": "audio/ogg" if detected == "audio/ogg" else "application/ogg",
            "audio/x-wav": "audio/wav",
            "image/jpg": "image/jpeg",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
                "application/zip"
            ),
        }.get(normalized_declared, normalized_declared)
        if normalized_declared == "application/octet-stream":
            return
        if normalized_declared != detected:
            raise ValidationError("declared MIME type does not match file content")

    @staticmethod
    def _validate_filename(filename: str) -> None:
        normalized = filename.strip()
        if (
            not normalized
            or normalized in {".", ".."}
            or "/" in normalized
            or "\\" in normalized
            or any(ord(character) < 32 or ord(character) == 127 for character in normalized)
        ):
            raise ValidationError("filename must be a safe plain filename")


async def _prepend(first: bytes, rest: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    yield first
    async for chunk in rest:
        yield chunk


async def _sniff_header(chunks: AsyncIterator[bytes], *, minimum_bytes: int = 16) -> bytes | None:
    header = bytearray()
    async for chunk in chunks:
        if chunk:
            header.extend(chunk)
            if len(header) >= minimum_bytes:
                break
    return bytes(header) if header else None


def _kind_for_mime(mime_type: str) -> ArtifactKind:
    top_level = mime_type.partition("/")[0]
    return {
        "video": ArtifactKind.VIDEO,
        "audio": ArtifactKind.AUDIO,
        "image": ArtifactKind.IMAGE,
        "text": ArtifactKind.TEXT,
        "application": ArtifactKind.DOCUMENT,
    }.get(top_level, ArtifactKind.BINARY)
