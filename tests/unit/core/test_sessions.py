"""Conversation session contract tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from diva.core.errors import ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.core.sessions import Session


def test_session_normalizes_and_freezes_data() -> None:
    data = {"capability": "video.trim"}
    session = Session(
        owner_user_id=UserId(42),
        chat_id=ChatId(-1001),
        state="  awaiting_file  ",
        data=data,
        updated_at=datetime(2026, 9, 23, 21, tzinfo=timezone(timedelta(hours=3))),
    )
    data["capability"] = "changed"

    assert session.state == "awaiting_file"
    assert session.data == {"capability": "video.trim"}
    assert session.updated_at == datetime(2026, 9, 23, 18, tzinfo=UTC)
    with pytest.raises(TypeError):
        session.data["capability"] = "changed"  # type: ignore[index]


def test_session_rejects_empty_state() -> None:
    with pytest.raises(ValidationError, match="state"):
        Session(UserId(42), ChatId(1), "  ", {}, datetime.now(UTC))


@pytest.mark.parametrize("data", [{"": "value"}, {1: "value"}, {"key": 1}])
def test_session_rejects_invalid_data(data: object) -> None:
    with pytest.raises(ValidationError, match="session data"):
        Session(
            UserId(42),
            ChatId(1),
            "ready",
            data,  # type: ignore[arg-type]  # runtime boundary validation
            datetime.now(UTC),
        )
