"""Managed subprocess execution without a shell."""

from __future__ import annotations

import asyncio
import os
import signal

from diva.application.ports.processes import ProcessLineHandler, ProcessRequest, ProcessResult
from diva.core.errors import OperationTimeoutError, TemporaryUnavailableError


class AsyncioProcessRunner:
    async def run(self, request: ProcessRequest) -> ProcessResult:
        try:
            process = await asyncio.create_subprocess_exec(
                *request.argv,
                cwd=request.cwd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as error:
            raise TemporaryUnavailableError("could not start external process") from error

        stdout_task = asyncio.create_task(
            _read_bounded(
                process.stdout,
                request.stdout_limit_bytes,
                request.stdout_line_handler,
            )
        )
        stderr_task = asyncio.create_task(_read_bounded(process.stderr, request.stderr_limit_bytes))
        try:
            async with asyncio.timeout(request.timeout.total_seconds()):
                returncode, stdout, stderr = await asyncio.gather(
                    process.wait(), stdout_task, stderr_task
                )
        except TimeoutError as error:
            await _stop(process)
            await _finish_readers(stdout_task, stderr_task)
            raise OperationTimeoutError("external process timed out") from error
        except asyncio.CancelledError:
            await _stop(process)
            await _finish_readers(stdout_task, stderr_task)
            raise

        return ProcessResult(request.argv, returncode, stdout, stderr)


async def _read_bounded(
    reader: asyncio.StreamReader | None,
    limit: int,
    line_handler: ProcessLineHandler | None = None,
) -> bytes:
    if reader is None:
        return b""
    chunks = bytearray()
    while chunk := await _read_next(reader, line_handler is not None):
        if line_handler is not None:
            await line_handler(chunk.rstrip(b"\r\n"))
        remaining = limit - len(chunks)
        if remaining > 0:
            chunks.extend(chunk[:remaining])
    return bytes(chunks)


async def _read_next(reader: asyncio.StreamReader, by_line: bool) -> bytes:
    if by_line:
        return await reader.readline()
    return await reader.read(64 * 1024)


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except TimeoutError:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        await process.wait()


async def _finish_readers(*tasks: asyncio.Task[bytes]) -> None:
    await asyncio.gather(*tasks, return_exceptions=True)
