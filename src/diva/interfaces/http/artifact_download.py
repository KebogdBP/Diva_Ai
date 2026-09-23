"""Authenticated temporary artifact download endpoint."""

from __future__ import annotations

from urllib.parse import quote

from aiohttp import web

from diva.application.artifact_access import ArtifactAccessService
from diva.application.ports.files import ArtifactStore, TemporaryLinkVerifier
from diva.core.errors import DivaError, ValidationError
from diva.core.identifiers import ArtifactId


def build_artifact_download_app(
    access: ArtifactAccessService,
    store: ArtifactStore,
    links: TemporaryLinkVerifier,
) -> web.Application:
    app = web.Application()

    async def download(request: web.Request) -> web.StreamResponse:
        try:
            artifact_id = ArtifactId.parse(request.match_info["artifact_id"])
            expires = _integer_query(request, "expires")
            signature = request.query["signature"]
            artifact = await access.get_for_signed_link(artifact_id)
            if not links.verify(artifact, expires=expires, signature=signature):
                raise ValidationError("temporary link signature is invalid")
            if not await store.verify(artifact):
                raise ValidationError("artifact integrity check failed")
            async with store.local_path(artifact) as path:
                return web.FileResponse(
                    path,
                    headers={
                        "Content-Disposition": (
                            "attachment; filename*=UTF-8''" + quote(artifact.filename, safe="")
                        ),
                        "Content-Type": artifact.mime_type,
                        "Cache-Control": "private, no-store",
                    },
                )
        except (DivaError, KeyError, ValueError):
            return web.Response(status=404, text="Not found")

    app.router.add_get("/artifacts/{artifact_id}", download)
    return app


def _integer_query(request: web.Request, name: str) -> int:
    value = int(request.query[name])
    if value < 0:
        raise ValueError("query value must not be negative")
    return value
