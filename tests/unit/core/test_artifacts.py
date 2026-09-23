"""Artifact and workspace contract tests."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
from typing import Any

import pytest

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole, Workspace
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId

CHECKSUM = "a" * 64


def make_artifact(
    *,
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    **overrides: Any,
) -> Artifact:
    values: dict[str, Any] = {
        "id": artifact_id,
        "operation_id": operation_id,
        "owner_user_id": user_id,
        "kind": ArtifactKind.VIDEO,
        "role": ArtifactRole.RESULT,
        "storage_key": "operations/one/results/video.mp4",
        "filename": "video.mp4",
        "mime_type": "video/mp4",
        "size_bytes": 1024,
        "checksum": CHECKSUM,
        "created_at": now,
        "expires_at": now + timedelta(hours=24),
        "metadata": {"codec": "h264"},
    }
    values.update(overrides)
    return Artifact(**values)


def test_artifact_normalizes_and_freezes_metadata(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
) -> None:
    source_metadata = {"codec": "h264"}
    artifact = make_artifact(
        artifact_id=artifact_id,
        operation_id=operation_id,
        user_id=user_id,
        now=now,
        storage_key="  operations/one/result.mp4  ",
        filename="  result.mp4  ",
        mime_type="VIDEO/MP4",
        checksum="A" * 64,
        metadata=source_metadata,
    )
    source_metadata["codec"] = "changed"

    assert artifact.storage_key == "operations/one/result.mp4"
    assert artifact.filename == "result.mp4"
    assert artifact.mime_type == "video/mp4"
    assert artifact.checksum == CHECKSUM
    assert artifact.metadata == {"codec": "h264"}
    with pytest.raises(TypeError):
        artifact.metadata["codec"] = "av1"  # type: ignore[index]  # immutable at runtime
    with pytest.raises(FrozenInstanceError):
        artifact.filename = "changed.mp4"  # type: ignore[misc]  # immutable at runtime


@pytest.mark.parametrize(
    "storage_key",
    ["", "   ", "/absolute/path", "a\\b", "a//b", "a/./b", "a/../b", "a/", "a\x00b"],
)
def test_artifact_rejects_unsafe_storage_key(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    storage_key: str,
) -> None:
    with pytest.raises(ValidationError, match=r"storage key|unsafe"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            storage_key=storage_key,
        )


@pytest.mark.parametrize(
    "filename",
    ["", "   ", "../x", "a/b", "a\\b", ".", "..", "a\x00b", "line\nbreak", "del\x7f"],
)
def test_artifact_rejects_unsafe_filename(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    filename: str,
) -> None:
    with pytest.raises(ValidationError, match="plain non-empty"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            filename=filename,
        )


@pytest.mark.parametrize("mime_type", ["", "video", "/mp4", "video/", "a/b/c"])
def test_artifact_rejects_invalid_mime_type(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    mime_type: str,
) -> None:
    with pytest.raises(ValidationError, match="MIME"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            mime_type=mime_type,
        )


@pytest.mark.parametrize("size", [-1, True])
def test_artifact_rejects_invalid_size(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    size: int,
) -> None:
    with pytest.raises(ValidationError, match="non-negative"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            size_bytes=size,
        )


@pytest.mark.parametrize("checksum", ["", "a" * 63, "g" * 64])
def test_artifact_rejects_invalid_checksum(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    checksum: str,
) -> None:
    with pytest.raises(ValidationError, match="SHA-256"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            checksum=checksum,
        )


@pytest.mark.parametrize("offset", [timedelta(0), timedelta(microseconds=-1)])
def test_artifact_expiry_must_follow_creation(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
    offset: timedelta,
) -> None:
    with pytest.raises(ValidationError, match="expiry"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            expires_at=now + offset,
        )


def test_artifact_metadata_requires_strings(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
) -> None:
    with pytest.raises(ValidationError, match="metadata"):
        make_artifact(
            artifact_id=artifact_id,
            operation_id=operation_id,
            user_id=user_id,
            now=now,
            metadata={"pages": 3},
        )


def test_workspace_ownership_and_artifact_expiry(
    artifact_id: ArtifactId,
    operation_id: OperationId,
    user_id: UserId,
    now: datetime,
) -> None:
    workspace = Workspace(operation_id, user_id, "operations/one")
    artifact = make_artifact(
        artifact_id=artifact_id,
        operation_id=operation_id,
        user_id=user_id,
        now=now,
    )

    assert artifact.belongs_to(workspace)
    assert not artifact.belongs_to(Workspace(operation_id, UserId(99), "operations/two"))
    assert not artifact.is_expired(at=artifact.expires_at - timedelta(microseconds=1))
    assert artifact.is_expired(at=artifact.expires_at)


def test_workspace_rejects_unsafe_prefix(operation_id: OperationId, user_id: UserId) -> None:
    with pytest.raises(ValidationError, match="relative storage key"):
        Workspace(operation_id, user_id, "/absolute/operation")
