"""Feature-flagged registry for independently composed Telegram routers."""

from __future__ import annotations

from aiogram import Dispatcher, Router

from diva.core.errors import ConflictError


class RouterRegistry:
    def __init__(self) -> None:
        self._routers: dict[str, tuple[Router, bool]] = {}

    def register(self, name: str, router: Router, *, enabled: bool) -> None:
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("router name must not be empty")
        if normalized_name in self._routers:
            raise ConflictError(f"router is already registered: {normalized_name}")
        self._routers[normalized_name] = (router, enabled)

    def enabled(self) -> tuple[Router, ...]:
        return tuple(
            router for name, (router, is_enabled) in sorted(self._routers.items()) if is_enabled
        )

    def include_in(self, dispatcher: Dispatcher) -> None:
        for router in self.enabled():
            dispatcher.include_router(router)
