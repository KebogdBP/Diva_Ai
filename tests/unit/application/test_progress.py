from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.application.progress import OperationProgressRecorder, ProgressPolicy
from diva.core.errors import ValidationError
from diva.core.identifiers import OperationId
from diva.core.media import MediaProgress, ProgressUnit

NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)
OPERATION_ID = OperationId(UUID("00000000-0000-4000-8000-000000000001"))


class Clock:
    def __init__(self, *values: datetime) -> None:
        self.values = list(values)

    def now(self) -> datetime:
        return self.values.pop(0)


class Events:
    def __init__(self) -> None:
        self.items = []

    def append(self, event) -> None:
        self.items.append(event)


class UnitOfWork:
    def __init__(self, events: Events) -> None:
        self.operation_events = events
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def commit(self) -> None:
        self.commits += 1


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> UUID:
        self.value += 1
        return UUID(f"00000000-0000-4000-8000-{self.value:012d}")


@pytest.mark.parametrize(
    "policy",
    [
        lambda: ProgressPolicy(minimum_interval=timedelta(seconds=-1)),
        lambda: ProgressPolicy(minimum_fraction_delta=0),
        lambda: ProgressPolicy(minimum_fraction_delta=1.1),
    ],
)
def test_progress_policy_rejects_invalid_limits(policy) -> None:
    with pytest.raises(ValidationError):
        policy()


def test_recorder_throttles_regressions_time_and_fraction_but_keeps_boundaries() -> None:
    times = (
        NOW,
        NOW + timedelta(milliseconds=100),
        NOW + timedelta(milliseconds=200),
        NOW + timedelta(seconds=2),
        NOW + timedelta(seconds=4),
        NOW + timedelta(seconds=4, milliseconds=100),
        NOW + timedelta(seconds=4, milliseconds=200),
    )
    events = Events()
    unit_of_work = UnitOfWork(events)
    recorder = OperationProgressRecorder(
        lambda: unit_of_work,
        OPERATION_ID,
        Clock(*times),
        Ids(),
        ProgressPolicy(timedelta(seconds=1), 0.1),
    )

    async def scenario() -> None:
        await recorder.report(MediaProgress(20, 100))
        await recorder.report(MediaProgress(10, 100))
        await recorder.report(MediaProgress(40, 100))
        await recorder.report(MediaProgress(25, 100))
        await recorder.report(MediaProgress(40, 100))
        await recorder.report(MediaProgress(1, 10, ProgressUnit.BYTES))
        await recorder.report(MediaProgress(10, 10, ProgressUnit.BYTES))

    asyncio.run(scenario())

    assert [item.data["fraction"] for item in events.items] == [0.2, 0.4, 0.1, 1.0]
    assert [item.data["unit"] for item in events.items] == [
        "time_ms",
        "time_ms",
        "bytes",
        "bytes",
    ]
    assert unit_of_work.commits == 4


def test_recorder_drops_duplicate_completion() -> None:
    events = Events()
    recorder = OperationProgressRecorder(
        lambda: UnitOfWork(events),
        OPERATION_ID,
        Clock(NOW, NOW + timedelta(seconds=2)),
        Ids(),
    )

    async def scenario() -> None:
        await recorder.report(MediaProgress(1, 1))
        await recorder.report(MediaProgress(2, 2))

    asyncio.run(scenario())
    assert len(events.items) == 1
