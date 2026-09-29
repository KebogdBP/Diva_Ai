"""HTTP content source with SSRF, redirect, timeout and partial-body defenses."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import PurePath
from typing import Protocol
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult

from diva.application.ports.files import IncomingContent
from diva.core.errors import TemporaryUnavailableError, ValidationError

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_ALLOWED_PUBLIC_PORTS = frozenset({80, 443})


class AddressResolver(Protocol):
    async def resolve(self, hostname: str, port: int) -> tuple[str, ...]: ...


class SystemAddressResolver:
    async def resolve(self, hostname: str, port: int) -> tuple[str, ...]:
        records = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            port,
            type=socket.SOCK_STREAM,
        )
        return tuple(sorted({str(record[4][0]) for record in records}))


class GuardedAiohttpResolver(AbstractResolver):
    def __init__(
        self,
        resolver: AddressResolver,
        allowed_private_hosts: frozenset[str],
    ) -> None:
        self._resolver = resolver
        self._allowed_private_hosts = allowed_private_hosts

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        addresses = await self._resolver.resolve(host, port)
        _validate_addresses(host, addresses, self._allowed_private_hosts)
        return [
            ResolveResult(
                hostname=host,
                host=address,
                port=port,
                family=socket.AF_INET6 if ":" in address else socket.AF_INET,
                proto=0,
                flags=0,
            )
            for address in addresses
        ]

    async def close(self) -> None:
        return None


class HttpContentSource:
    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 30,
        max_redirects: int = 3,
        chunk_size: int = 64 * 1024,
        resolver: AddressResolver | None = None,
        allowed_private_hosts: frozenset[str] = frozenset(),
    ) -> None:
        if timeout_seconds <= 0:
            raise ValidationError("HTTP timeout must be positive")
        if max_redirects < 0:
            raise ValidationError("HTTP redirect limit must not be negative")
        if chunk_size <= 0:
            raise ValidationError("HTTP chunk size must be positive")
        self._url = url
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_redirects = max_redirects
        self._chunk_size = chunk_size
        self._resolver = resolver or SystemAddressResolver()
        self._allowed_private_hosts = allowed_private_hosts

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        guarded_resolver = GuardedAiohttpResolver(
            self._resolver,
            self._allowed_private_hosts,
        )
        connector = aiohttp.TCPConnector(resolver=guarded_resolver, use_dns_cache=False)
        session = aiohttp.ClientSession(timeout=self._timeout, connector=connector)
        response: aiohttp.ClientResponse | None = None
        try:
            current_url = self._url
            for redirect_count in range(self._max_redirects + 1):
                await self._validate_url(current_url)
                response = await session.get(
                    current_url,
                    allow_redirects=False,
                    timeout=self._timeout,
                )
                if response.status not in _REDIRECT_STATUSES:
                    break
                location = response.headers.get("Location")
                response.release()
                response = None
                if location is None:
                    raise ValidationError("HTTP redirect has no Location header")
                if redirect_count == self._max_redirects:
                    raise ValidationError("HTTP redirect limit exceeded")
                current_url = urljoin(current_url, location)

            if response is None:
                raise TemporaryUnavailableError("HTTP response was not created")
            if response.status >= 500:
                raise TemporaryUnavailableError(f"HTTP server returned {response.status}")
            if response.status != 200:
                raise ValidationError(f"HTTP server returned {response.status}")

            declared_size = _content_length(response.headers.get("Content-Length"))
            declared_mime = response.headers.get("Content-Type")
            filename = _response_filename(response, current_url)
            chunks = _checked_chunks(response, declared_size, self._chunk_size)
            yield IncomingContent(filename, declared_mime, declared_size, chunks)
        except TimeoutError as error:
            raise TemporaryUnavailableError("HTTP download timed out") from error
        except aiohttp.ClientError as error:
            raise TemporaryUnavailableError("HTTP download failed") from error
        finally:
            if response is not None:
                response.release()
            await session.close()

    async def _validate_url(self, url: str) -> None:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
            raise ValidationError("only absolute HTTP(S) URLs are allowed")
        if parsed.username is not None or parsed.password is not None:
            raise ValidationError("HTTP URL credentials are not allowed")
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError as error:
            raise ValidationError("HTTP URL port is invalid") from error
        if port not in _ALLOWED_PUBLIC_PORTS and parsed.hostname not in self._allowed_private_hosts:
            raise ValidationError("HTTP URL uses a disallowed public port")
        addresses = await self._resolver.resolve(parsed.hostname, port)
        _validate_addresses(parsed.hostname, addresses, self._allowed_private_hosts)


async def _checked_chunks(
    response: aiohttp.ClientResponse,
    declared_size: int | None,
    chunk_size: int,
) -> AsyncIterator[bytes]:
    received = 0
    async for chunk in response.content.iter_chunked(chunk_size):
        received += len(chunk)
        yield chunk
    if declared_size is not None and received != declared_size:
        raise TemporaryUnavailableError("HTTP response body was incomplete")


def _content_length(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError as error:
        raise ValidationError("HTTP Content-Length is invalid") from error
    if value < 0:
        raise ValidationError("HTTP Content-Length is invalid")
    return value


def _response_filename(response: aiohttp.ClientResponse, url: str) -> str:
    disposition = response.content_disposition
    candidate = disposition.filename if disposition is not None else None
    if not candidate:
        candidate = PurePath(unquote(urlsplit(url).path)).name or "download.bin"
    normalized = candidate.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not normalized or normalized in {".", ".."} or "\x00" in normalized:
        return "download.bin"
    return normalized


def _validate_addresses(
    hostname: str,
    addresses: tuple[str, ...],
    allowed_private_hosts: frozenset[str],
) -> None:
    if not addresses:
        raise ValidationError("HTTP host did not resolve")
    for raw_address in addresses:
        address = ipaddress.ip_address(raw_address)
        if not address.is_global and hostname not in allowed_private_hosts:
            raise ValidationError("HTTP URL resolves to a non-public address")
