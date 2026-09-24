"""Safe asynchronous subprocess contract."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Protocol

from diva.core.errors import ValidationError

type ProcessLineHandler = Callable[[bytes], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ProcessRequest:
    argv: tuple[str, ...]
    timeout: timedelta
    cwd: Path | None = None
    stdout_limit_bytes: int = 2 * 1024 * 1024
    stderr_limit_bytes: int = 2 * 1024 * 1024
    stdout_line_handler: ProcessLineHandler | None = None

    def __post_init__(self) -> None:
        if not self.argv or any(not argument or "\x00" in argument for argument in self.argv):
            raise ValidationError("process arguments must be non-empty and contain no null bytes")
        if self.timeout <= timedelta(0):
            raise ValidationError("process timeout must be positive")
        if self.stdout_limit_bytes <= 0 or self.stderr_limit_bytes <= 0:
            raise ValidationError("process output limits must be positive")


@dataclass(frozen=True, slots=True)
class ProcessResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: bytes


class ProcessRunner(Protocol):
    async def run(self, request: ProcessRequest) -> ProcessResult: ...
