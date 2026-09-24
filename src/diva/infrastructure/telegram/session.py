"""Build aiogram sessions for the public or local Telegram Bot API."""

from __future__ import annotations

from pathlib import Path

from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import FilesPathWrapper, TelegramAPIServer


class MappedLocalFiles(FilesPathWrapper):
    """Map Bot API container paths to its host bind mount."""

    def __init__(
        self,
        local_root: Path,
        *,
        server_root: Path = Path("/var/lib/telegram-bot-api"),
    ) -> None:
        self._local_root = local_root
        self._server_root = server_root

    def to_local(self, path: Path | str) -> Path:
        try:
            relative = Path(path).relative_to(self._server_root)
        except ValueError as error:
            raise ValueError("Telegram file path is outside the configured server root") from error
        if ".." in relative.parts:
            raise ValueError("Telegram file path contains traversal")
        candidate = (self._local_root / relative).resolve()
        try:
            candidate.relative_to(self._local_root.resolve())
        except ValueError as error:
            raise ValueError("Telegram file path escapes the configured local root") from error
        return candidate

    def to_server(self, path: Path | str) -> Path:
        candidate = Path(path)
        try:
            relative = candidate.relative_to(self._local_root)
        except ValueError:
            return candidate
        return self._server_root / relative


def build_telegram_session(
    *,
    api_base_url: str | None,
    timeout_seconds: int,
    local_files_root: Path | None = None,
) -> AiohttpSession:
    if api_base_url is None:
        return AiohttpSession(timeout=timeout_seconds)
    api_options: dict[str, object] = {"is_local": True}
    if local_files_root is not None:
        api_options["wrap_local_file"] = MappedLocalFiles(local_files_root)
    return AiohttpSession(
        api=TelegramAPIServer.from_base(api_base_url, **api_options),
        timeout=timeout_seconds,
    )
