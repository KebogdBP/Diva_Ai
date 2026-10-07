from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from diva.application.file_intake import IntakePolicy
from diva.application.media_actions import (
    MediaAction,
    MediaActionService,
    MediaDownloadService,
    supported_media_actions,
)
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import (
    CapabilityDisabledError,
    NotFoundError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.media import TimeRange

NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
ARTIFACT_ID = ArtifactId(UUID("00000000-0000-4000-8000-000000000001"))


def artifact(kind: ArtifactKind, *, expired: bool = False) -> Artifact:
    created = NOW - timedelta(hours=2) if expired else NOW
    return Artifact(
        ARTIFACT_ID,
        OperationId(UUID("00000000-0000-4000-8000-000000000002")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        "workspaces/42/op/artifacts/file",
        "input.bin",
        "video/mp4" if kind is ArtifactKind.VIDEO else "audio/mpeg",
        10,
        "a" * 64,
        created,
        created + timedelta(hours=1),
        {},
    )


class Artifacts:
    def __init__(self, item: Artifact | None) -> None:
        self.item = item

    def get_for_owner(self, artifact_id, owner_user_id):
        if (
            self.item is None
            or self.item.id != artifact_id
            or self.item.owner_user_id != owner_user_id
        ):
            return None
        return self.item


class UnitOfWork:
    def __init__(self, item: Artifact | None) -> None:
        self.artifacts = Artifacts(item)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class Clock:
    def now(self):
        return NOW


class Workflow:
    def __init__(self) -> None:
        self.calls = []

    async def execute(self, source_factory, **kwargs):
        async def progress(value) -> None:
            return None

        source = await source_factory(progress)
        self.calls.append((source, kwargs))
        return SimpleNamespace(
            operation_id=OperationId(UUID("00000000-0000-4000-8000-000000000003")),
            duplicate=False,
        )


def service(item: Artifact | None, handlers) -> tuple[MediaActionService, Workflow]:
    workflow = Workflow()
    policy = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"video/mp4"}))
    return (
        MediaActionService(
            lambda: UnitOfWork(item),
            workflow,  # type: ignore[arg-type]
            handlers,
            policy,
            Clock(),
        ),
        workflow,
    )


def test_available_actions_follow_kind_and_enabled_handlers() -> None:
    async def handler(item, progress):
        return object()

    actions, _ = service(
        artifact(ArtifactKind.VIDEO),
        {
            MediaAction.VIDEO_CONVERT: handler,
            MediaAction.AUDIO_EXTRACT: handler,
            MediaAction.AUDIO_CONVERT: handler,
            MediaAction.IMAGE_RESIZE: handler,
        },
    )
    assert actions.available_actions(artifact(ArtifactKind.VIDEO)) == (
        MediaAction.VIDEO_CONVERT,
        MediaAction.AUDIO_EXTRACT,
    )
    assert actions.available_actions(artifact(ArtifactKind.AUDIO)) == (MediaAction.AUDIO_CONVERT,)
    assert actions.available_actions(artifact(ArtifactKind.IMAGE)) == (MediaAction.IMAGE_RESIZE,)
    assert MediaAction.DOCUMENT_INSPECT in supported_media_actions(artifact(ArtifactKind.DOCUMENT))
    assert actions.available_actions(artifact(ArtifactKind.TEXT)) == ()
    assert supported_media_actions(artifact(ArtifactKind.BINARY)) == ()


def test_execute_resolves_owned_artifact_and_runs_workflow() -> None:
    source = object()
    calls = []

    async def handler(item, progress):
        calls.append((item, progress))
        return source

    actions, workflow = service(artifact(ArtifactKind.VIDEO), {MediaAction.VIDEO_CONVERT: handler})
    result = asyncio.run(
        actions.execute(
            MediaAction.VIDEO_CONVERT,
            ARTIFACT_ID,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="callback:1",
        )
    )
    assert not result.duplicate
    assert calls[0][0].id == ARTIFACT_ID
    assert workflow.calls[0][0] is source
    assert workflow.calls[0][1]["capability_id"] == "video.convert"
    assert workflow.calls[0][1]["target"].chat_id == 100


def test_execute_trim_uses_explicit_time_range() -> None:
    calls = []

    async def trim_handler(item, time_range, progress):
        calls.append((item, time_range, progress))
        return object()

    workflow = Workflow()
    actions = MediaActionService(
        lambda: UnitOfWork(artifact(ArtifactKind.VIDEO)),
        workflow,  # type: ignore[arg-type]
        {},
        IntakePolicy(100, 0, timedelta(hours=1), frozenset({"video/mp4"})),
        Clock(),
        trim_handlers={MediaAction.VIDEO_TRIM: trim_handler},
    )
    selected_range = TimeRange(12_000, 63_000)

    result = asyncio.run(
        actions.execute(
            MediaAction.VIDEO_TRIM,
            ARTIFACT_ID,
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="trim:1",
            time_range=selected_range,
        )
    )

    assert not result.duplicate
    assert actions.available_actions(artifact(ArtifactKind.VIDEO)) == (MediaAction.VIDEO_TRIM,)
    assert calls[0][1] == selected_range
    with pytest.raises(ValidationError, match="requires a time range"):
        asyncio.run(
            actions.execute(
                MediaAction.VIDEO_TRIM,
                ARTIFACT_ID,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="trim:missing",
            )
        )


@pytest.mark.parametrize("item", [None, artifact(ArtifactKind.VIDEO, expired=True)])
def test_execute_rejects_missing_or_expired_artifact(item: Artifact | None) -> None:
    actions, _ = service(item, {})
    with pytest.raises(NotFoundError):
        asyncio.run(
            actions.execute(
                MediaAction.VIDEO_CONVERT,
                ARTIFACT_ID,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="callback:1",
            )
        )


def test_execute_rejects_wrong_kind_and_disabled_action() -> None:
    async def handler(item, progress):
        return object()

    audio_actions, _ = service(artifact(ArtifactKind.AUDIO), {MediaAction.VIDEO_CONVERT: handler})
    with pytest.raises(UnsupportedInputError):
        asyncio.run(
            audio_actions.execute(
                MediaAction.VIDEO_CONVERT,
                ARTIFACT_ID,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="wrong",
            )
        )

    disabled, _ = service(artifact(ArtifactKind.VIDEO), {})
    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            disabled.execute(
                MediaAction.VIDEO_CONVERT,
                ARTIFACT_ID,
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="disabled",
            )
        )


def test_media_download_runs_selected_handler_through_workflow() -> None:
    workflow = Workflow()
    source = object()
    calls = []

    async def handler(url, video_height, audio_bitrate_kbps, time_range, progress):
        calls.append((url, video_height, audio_bitrate_kbps, time_range, progress))
        return source

    policy = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"video/mp4"}))
    downloads = MediaDownloadService(  # type: ignore[arg-type]
        workflow,
        {"video": handler, "audio": handler, "audio_playlist": handler},
        policy,
    )
    result = asyncio.run(
        downloads.execute(
            "video",
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="download:1",
            time_range=TimeRange(1_000, 2_000),
        )
    )

    assert not result.duplicate
    assert calls[0][0] == "https://example.com/video"
    assert calls[0][1:3] == (720, None)
    assert calls[0][3] == TimeRange(1_000, 2_000)
    assert workflow.calls[0][0] is source
    assert workflow.calls[0][1]["capability_id"] == "video.download"

    audio_range = TimeRange(3_000, 9_000)
    audio_result = asyncio.run(
        downloads.execute(
            "audio",
            "https://example.com/video",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="audio-download:1",
            audio_bitrate_kbps=320,
            time_range=audio_range,
        )
    )
    assert not audio_result.duplicate
    assert calls[1][1:4] == (None, 320, audio_range)
    assert workflow.calls[1][1]["capability_id"] == "audio.download"

    playlist_result = asyncio.run(
        downloads.execute(
            "audio_playlist",
            "https://example.com/playlist",
            owner_user_id=UserId(42),
            chat_id=100,
            idempotency_key="audio-playlist:1",
        )
    )
    assert not playlist_result.duplicate
    assert calls[2][1:4] == (None, 192, None)
    assert workflow.calls[2][1]["capability_id"] == "audio.download"


def test_media_download_rejects_disabled_module() -> None:
    policy = IntakePolicy(100, 0, timedelta(hours=1), frozenset({"video/mp4"}))
    downloads = MediaDownloadService(Workflow(), {}, policy)  # type: ignore[arg-type]

    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            downloads.execute(
                "video",
                "https://example.com/video",
                owner_user_id=UserId(42),
                chat_id=100,
                idempotency_key="download:1",
            )
        )
