"""Immutable artifact and workspace references without filesystem leakage."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.time import as_utc

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


class ArtifactKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    DOCUMENT = "document"
    TEXT = "text"
    BINARY = "binary"


class ArtifactRole(StrEnum):
    INPUT = "input"
    INTERMEDIATE = "intermediate"
    RESULT = "result"


def _validate_storage_key(value: str, *, field_name: str) -> str:
    normalized = value.strip()
    parts = normalized.split("/")
    if not normalized or normalized.startswith("/") or "\\" in normalized or "\x00" in normalized:
        raise ValidationError(f"{field_name} must be a relative storage key")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValidationError(f"{field_name} contains an unsafe path segment")
    return normalized


@dataclass(frozen=True, slots=True)
class Workspace:
    """Logical operation workspace owned by exactly one user and operation."""

    operation_id: OperationId
    owner_user_id: UserId
    storage_prefix: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "storage_prefix",
            _validate_storage_key(self.storage_prefix, field_name="workspace storage prefix"),
        )

    def owns(self, *, operation_id: OperationId, owner_user_id: UserId) -> bool:
        return self.operation_id == operation_id and self.owner_user_id == owner_user_id


@dataclass(frozen=True, slots=True)
class Artifact:
    """Metadata for immutable content managed through an ArtifactStore."""

    id: ArtifactId
    operation_id: OperationId
    owner_user_id: UserId
    kind: ArtifactKind
    role: ArtifactRole
    storage_key: str
    filename: str
    mime_type: str
    size_bytes: int
    checksum: str
    created_at: datetime
    expires_at: datetime
    metadata: Mapping[str, str]

    def __post_init__(self) -> None:
        storage_key = _validate_storage_key(self.storage_key, field_name="artifact storage key")
        filename = self.filename.strip()
        mime_type = self.mime_type.strip().lower()
        checksum = self.checksum.strip().lower()
        created_at = as_utc(self.created_at)
        expires_at = as_utc(self.expires_at)

        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or "\x00" in filename
            or filename in {".", ".."}
            or any(ord(character) < 32 or ord(character) == 127 for character in filename)
        ):
            raise ValidationError("filename must be a plain non-empty filename")
        if mime_type.count("/") != 1 or any(not part for part in mime_type.split("/")):
            raise ValidationError("MIME type must have type/subtype form")
        if isinstance(self.size_bytes, bool) or self.size_bytes < 0:
            raise ValidationError("artifact size must be a non-negative integer")
        if _SHA256_PATTERN.fullmatch(checksum) is None:
            raise ValidationError("checksum must be a lowercase SHA-256 digest")
        if expires_at <= created_at:
            raise ValidationError("artifact expiry must follow its creation time")
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in self.metadata.items()
        ):
            raise ValidationError("artifact metadata must contain string keys and values")

        object.__setattr__(self, "storage_key", storage_key)
        object.__setattr__(self, "filename", filename)
        object.__setattr__(self, "mime_type", mime_type)
        object.__setattr__(self, "checksum", checksum)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "expires_at", expires_at)
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))

    def belongs_to(self, workspace: Workspace) -> bool:
        """Check both operation and user ownership before content access."""
        return workspace.owns(
            operation_id=self.operation_id,
            owner_user_id=self.owner_user_id,
        )

    def is_expired(self, *, at: datetime) -> bool:
        """Treat the exact expiry instant as expired."""
        return as_utc(at) >= self.expires_at
