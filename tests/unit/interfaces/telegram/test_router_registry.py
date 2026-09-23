from __future__ import annotations

import pytest
from aiogram import Dispatcher, Router

from diva.core.errors import ConflictError
from diva.interfaces.telegram.router_registry import RouterRegistry


def test_registry_includes_only_enabled_routers_in_name_order() -> None:
    registry = RouterRegistry()
    second = Router(name="second")
    first = Router(name="first")
    disabled = Router(name="disabled")
    registry.register("second", second, enabled=True)
    registry.register("first", first, enabled=True)
    registry.register("disabled", disabled, enabled=False)

    assert registry.enabled() == (first, second)
    dispatcher = Dispatcher()
    registry.include_in(dispatcher)
    assert tuple(dispatcher.sub_routers) == (first, second)


def test_registry_rejects_empty_and_duplicate_names() -> None:
    registry = RouterRegistry()
    registry.register("common", Router(), enabled=True)

    with pytest.raises(ConflictError):
        registry.register("common", Router(), enabled=True)
    with pytest.raises(ValueError, match="must not be empty"):
        registry.register(" ", Router(), enabled=True)
