"""Explicit result value tests."""

from __future__ import annotations

from diva.core.errors import ValidationError
from diva.core.result import Failure, Result, Success


def describe(result: Result[int, ValidationError]) -> str:
    if isinstance(result, Success):
        return f"value:{result.value}"
    return f"error:{result.error.code}"


def test_success_carries_value() -> None:
    assert describe(Success(7)) == "value:7"


def test_failure_carries_typed_error() -> None:
    assert describe(Failure(ValidationError("bad input"))) == "error:validation"
