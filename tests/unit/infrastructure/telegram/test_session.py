from __future__ import annotations

import asyncio

from diva.infrastructure.telegram.session import build_telegram_session


def test_session_uses_public_api_by_default() -> None:
    session = build_telegram_session(api_base_url=None, timeout_seconds=30)
    assert not session.api.is_local
    assert session.timeout == 30
    asyncio.run(session.close())


def test_session_uses_local_api_when_configured() -> None:
    session = build_telegram_session(
        api_base_url="http://127.0.0.1:8081",
        timeout_seconds=120,
    )
    assert session.api.is_local
    assert session.api.base.startswith("http://127.0.0.1:8081")
    assert session.timeout == 120
    asyncio.run(session.close())
