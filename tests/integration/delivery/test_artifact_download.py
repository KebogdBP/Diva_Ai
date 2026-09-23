from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from aiohttp.test_utils import TestClient, TestServer

from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import NotFoundError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.interfaces.http.artifact_download import build_artifact_download_app

NOW = datetime(2026, 9, 23, 18, tzinfo=UTC)


def artifact() -> Artifact:
    return Artifact(
        ArtifactId(UUID("30000000-0000-4000-8000-000000000001")),
        OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        UserId(42),
        ArtifactKind.TEXT,
        ArtifactRole.RESULT,
        "workspaces/42/00000000-0000-4000-8000-000000000001/artifacts/item",
        "result.txt",
        "text/plain",
        7,
        "a" * 64,
        NOW,
        NOW + timedelta(hours=1),
        {},
    )


class Access:
    def __init__(self, item: Artifact | None) -> None:
        self.item = item

    async def get_for_signed_link(self, artifact_id: ArtifactId) -> Artifact:
        if self.item is None:
            raise NotFoundError()
        return self.item


class Store:
    def __init__(self, path: Path, *, valid: bool = True) -> None:
        self.path = path
        self.valid = valid

    async def verify(self, item: Artifact) -> bool:
        return self.valid

    @asynccontextmanager
    async def local_path(self, item: Artifact):
        yield self.path


class Links:
    def __init__(self, valid: bool = True) -> None:
        self.valid = valid

    def verify(self, item: Artifact, *, expires: int, signature: str) -> bool:
        return self.valid and signature == "valid" and expires == 100


async def request(app, path: str) -> tuple[int, bytes, dict[str, str]]:
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    try:
        response = await client.get(path)
        return response.status, await response.read(), dict(response.headers)
    finally:
        await client.close()


def test_valid_signed_download_streams_file_with_private_headers(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    path.write_bytes(b"content")
    item = artifact()
    app = build_artifact_download_app(Access(item), Store(path), Links())

    status, body, headers = asyncio.run(
        request(app, f"/artifacts/{item.id}?expires=100&signature=valid")
    )

    assert status == 200
    assert body == b"content"
    assert headers["Content-Type"].startswith("text/plain")
    assert headers["Cache-Control"] == "private, no-store"


def test_invalid_or_missing_link_state_is_indistinguishable(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    path.write_bytes(b"content")
    item = artifact()
    scenarios = [
        (Access(item), Store(path), Links(False), f"/artifacts/{item.id}?expires=100&signature=x"),
        (Access(None), Store(path), Links(), f"/artifacts/{item.id}?expires=100&signature=valid"),
        (
            Access(item),
            Store(path, valid=False),
            Links(),
            f"/artifacts/{item.id}?expires=100&signature=valid",
        ),
        (Access(item), Store(path), Links(), f"/artifacts/{item.id}"),
        (Access(item), Store(path), Links(), "/artifacts/not-a-uuid?expires=100&signature=valid"),
        (Access(item), Store(path), Links(), f"/artifacts/{item.id}?expires=-1&signature=valid"),
    ]
    for access, store, links, url in scenarios:
        status, body, _ = asyncio.run(
            request(build_artifact_download_app(access, store, links), url)
        )
        assert status == 404
        assert body == b"Not found"
