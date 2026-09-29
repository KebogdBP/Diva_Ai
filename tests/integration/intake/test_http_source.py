from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from diva.core.errors import TemporaryUnavailableError, ValidationError
from diva.infrastructure.intake.http import HttpContentSource, _content_length


class Resolver:
    def __init__(self, default: str = "8.8.8.8") -> None:
        self.default = default

    async def resolve(self, hostname: str, port: int) -> tuple[str, ...]:
        if hostname in {"blocked.invalid", "127.0.0.1"}:
            return ("127.0.0.1",)
        return (self.default,)


@asynccontextmanager
async def local_server() -> AsyncIterator[str]:
    app = web.Application()

    async def ok(request: web.Request) -> web.Response:
        return web.Response(
            body=b"\x89PNG\r\n\x1a\ncontent",
            content_type="image/png",
            headers={"Content-Disposition": 'attachment; filename="picture.png"'},
        )

    async def redirect(request: web.Request) -> web.Response:
        raise web.HTTPFound("/ok")

    async def blocked_redirect(request: web.Request) -> web.Response:
        raise web.HTTPFound("http://blocked.invalid/private")

    async def loop(request: web.Request) -> web.Response:
        raise web.HTTPFound("/loop")

    async def empty(request: web.Request) -> web.Response:
        return web.Response(body=b"", content_type="application/octet-stream")

    async def partial(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Length": "20"})
        await response.prepare(request)
        await response.write(b"short")
        request.transport.close()  # type: ignore[union-attr]
        return response

    async def slow(request: web.Request) -> web.Response:
        await asyncio.sleep(0.2)
        return web.Response(body=b"late")

    async def status(request: web.Request) -> web.Response:
        return web.Response(status=int(request.match_info["code"]))

    app.router.add_get("/ok", ok)
    app.router.add_get("/redirect", redirect)
    app.router.add_get("/blocked-redirect", blocked_redirect)
    app.router.add_get("/loop", loop)
    app.router.add_get("/empty", empty)
    app.router.add_get("/partial", partial)
    app.router.add_get("/slow", slow)
    app.router.add_get("/status/{code}", status)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = site._server
    assert server is not None
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


async def read(source: HttpContentSource) -> tuple[object, bytes]:
    async with source.open() as incoming:
        body = b"".join([chunk async for chunk in incoming.chunks])
        return incoming, body


def test_streams_response_metadata_and_follows_bounded_redirect() -> None:
    async def scenario() -> None:
        async with local_server() as base_url:
            source = HttpContentSource(
                f"{base_url}/redirect",
                allowed_private_hosts=frozenset({"127.0.0.1"}),
                chunk_size=3,
            )
            incoming, body = await read(source)
            assert incoming.filename == "picture.png"
            assert incoming.declared_mime_type == "image/png"
            assert incoming.declared_size_bytes == len(body)
            assert body.startswith(b"\x89PNG")

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("path", "error_type"),
    [
        ("/loop", ValidationError),
        ("/status/404", ValidationError),
        ("/status/500", TemporaryUnavailableError),
        ("/partial", TemporaryUnavailableError),
        ("/slow", TemporaryUnavailableError),
    ],
)
def test_redirect_status_partial_and_timeout_failures(
    path: str,
    error_type: type[Exception],
) -> None:
    async def scenario() -> None:
        async with local_server() as base_url:
            source = HttpContentSource(
                f"{base_url}{path}",
                allowed_private_hosts=frozenset({"127.0.0.1"}),
                max_redirects=1,
                timeout_seconds=0.05 if path == "/slow" else 2,
            )
            with pytest.raises(error_type):
                await read(source)

    asyncio.run(scenario())


def test_every_redirect_target_is_revalidated_for_ssrf() -> None:
    async def scenario() -> None:
        async with local_server() as base_url:
            source = HttpContentSource(
                f"{base_url}/blocked-redirect",
                resolver=Resolver(),
                allowed_private_hosts=frozenset({"127.0.0.1"}),
            )
            with pytest.raises(ValidationError, match="non-public"):
                await read(source)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:password@example.com/file",
        "https://example.com:8443/file",
        "http://example.com:99999/file",
    ],
)
def test_rejects_unsafe_urls_before_request(url: str) -> None:
    with pytest.raises(ValidationError):
        asyncio.run(read(HttpContentSource(url, resolver=Resolver())))


def test_rejects_private_resolution_and_empty_dns() -> None:
    with pytest.raises(ValidationError, match="non-public"):
        asyncio.run(
            read(HttpContentSource("http://example.test/file", resolver=Resolver("127.0.0.1")))
        )

    class EmptyResolver:
        async def resolve(self, hostname: str, port: int) -> tuple[str, ...]:
            return ()

    with pytest.raises(ValidationError, match="did not resolve"):
        asyncio.run(read(HttpContentSource("http://example.test/file", resolver=EmptyResolver())))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout_seconds": 0},
        {"max_redirects": -1},
        {"chunk_size": 0},
    ],
)
def test_constructor_rejects_invalid_limits(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        HttpContentSource("https://example.com/file", **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("raw", ["not-a-number", "-1"])
def test_content_length_parser_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ValidationError):
        _content_length(raw)


def test_content_length_parser_accepts_absent_and_zero() -> None:
    assert _content_length(None) is None
    assert _content_length("0") == 0
