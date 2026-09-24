from __future__ import annotations

import asyncio
import sys
from datetime import timedelta

import pytest

from diva.application.ports.processes import ProcessRequest
from diva.core.errors import OperationTimeoutError, TemporaryUnavailableError
from diva.infrastructure.processes import AsyncioProcessRunner


def test_runner_preserves_arguments_and_bounds_output() -> None:
    result = asyncio.run(
        AsyncioProcessRunner().run(
            ProcessRequest(
                (sys.executable, "-c", "import sys;print(sys.argv[1]);print('x'*20)", "a;echo bad"),
                timedelta(seconds=5),
                stdout_limit_bytes=12,
            )
        )
    )
    assert result.returncode == 0
    assert result.argv[-1] == "a;echo bad"
    assert result.stdout == b"a;echo bad\nx"


def test_runner_streams_stdout_lines_without_losing_captured_output() -> None:
    lines: list[bytes] = []

    async def handle(line: bytes) -> None:
        lines.append(line)

    result = asyncio.run(
        AsyncioProcessRunner().run(
            ProcessRequest(
                (sys.executable, "-c", "print('first');print('second')"),
                timedelta(seconds=5),
                stdout_line_handler=handle,
            )
        )
    )
    assert result.stdout == b"first\nsecond\n"
    assert lines == [b"first", b"second"]


def test_runner_maps_missing_executable() -> None:
    with pytest.raises(TemporaryUnavailableError, match="start"):
        asyncio.run(
            AsyncioProcessRunner().run(
                ProcessRequest(("diva-certainly-missing-executable",), timedelta(seconds=1))
            )
        )


def test_runner_stops_timed_out_process() -> None:
    with pytest.raises(OperationTimeoutError):
        asyncio.run(
            AsyncioProcessRunner().run(
                ProcessRequest(
                    (sys.executable, "-c", "import time; time.sleep(60)"),
                    timedelta(milliseconds=20),
                )
            )
        )


def test_runner_stops_cancelled_process() -> None:
    async def scenario() -> None:
        task = asyncio.create_task(
            AsyncioProcessRunner().run(
                ProcessRequest(
                    (sys.executable, "-c", "import time; time.sleep(60)"),
                    timedelta(minutes=1),
                )
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
