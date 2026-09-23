"""UTC time boundary tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from diva.core.errors import ValidationError
from diva.core.time import SystemClock, as_utc


def test_system_clock_returns_aware_utc_time() -> None:
    value = SystemClock().now()

    assert value.tzinfo is UTC
    assert value.utcoffset() == timedelta(0)


def test_as_utc_normalizes_aware_datetime() -> None:
    source = datetime(2026, 9, 23, 21, tzinfo=timezone(timedelta(hours=3)))

    assert as_utc(source) == datetime(2026, 9, 23, 18, tzinfo=UTC)
    assert as_utc(source).tzinfo is UTC


def test_as_utc_rejects_naive_datetime() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        as_utc(datetime(2026, 9, 23, 18))
