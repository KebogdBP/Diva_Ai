from __future__ import annotations

import asyncio
from pathlib import Path

from diva.infrastructure.telegram.session import MappedLocalFiles, build_telegram_session


def test_session_uses_public_api_by_default() -> None:
    session = build_telegram_session(api_base_url=None, timeout_seconds=30)
    assert not session.api.is_local
    assert session.timeout == 30
    asyncio.run(session.close())


def test_session_uses_local_api_when_configured() -> None:
    session = build_telegram_session(
        api_base_url="http://127.0.0.1:8081",
        timeout_seconds=120,
        local_files_root=Path("/srv/telegram-files"),
    )
    assert session.api.is_local
    assert session.api.base.startswith("http://127.0.0.1:8081")
    assert session.api.wrap_local_file.to_local(
        "/var/lib/telegram-bot-api/token/videos/file.mp4"
    ) == Path("/srv/telegram-files/token/videos/file.mp4")
    assert session.timeout == 120
    asyncio.run(session.close())


def test_local_file_mapping_rejects_unexpected_server_path() -> None:
    wrapper = MappedLocalFiles(Path("/srv/telegram-files"))

    try:
        wrapper.to_local("/etc/passwd")
    except ValueError as error:
        assert "outside" in str(error)
    else:
        raise AssertionError("unexpected Telegram path must be rejected")

    try:
        wrapper.to_local("/var/lib/telegram-bot-api/../secret")
    except ValueError as error:
        assert "traversal" in str(error)
    else:
        raise AssertionError("path traversal must be rejected")
