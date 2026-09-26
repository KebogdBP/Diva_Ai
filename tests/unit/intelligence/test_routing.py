from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from diva.core.errors import (
    CapabilityDisabledError,
    ExternalServiceUnavailableError,
    ValidationError,
)
from diva.intelligence.chat import ChatMessage, ChatModelRequest, ChatModelResponse, ChatRole
from diva.intelligence.language import StructuredModelRequest, StructuredModelResponse
from diva.intelligence.routing import (
    ChatModelRoute,
    LanguageModelRoute,
    VersionedChatModelRouter,
    VersionedLanguageModelRouter,
)


@dataclass
class Provider:
    provider_id: str
    outcome: StructuredModelResponse | Exception
    calls: int = 0

    async def complete(self, request: StructuredModelRequest) -> StructuredModelResponse:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def request(task: str = "document.extract") -> StructuredModelRequest:
    return StructuredModelRequest(task, "v1", "model", "safe", "{}", "result", {}, 10)


def test_router_falls_back_only_after_transient_failure() -> None:
    primary = Provider("primary", ExternalServiceUnavailableError("down"))
    fallback = Provider("fallback", StructuredModelResponse({"ok": True}, 1, 2, 3))
    router = VersionedLanguageModelRouter(
        "advanced-v1",
        (
            LanguageModelRoute("primary-v1", primary, frozenset({"document.extract"})),
            LanguageModelRoute("fallback-v1", fallback, frozenset({"document.extract"})),
        ),
    )

    response = asyncio.run(router.complete(request()))

    assert response.data == {"ok": True}
    assert (primary.calls, fallback.calls) == (1, 1)
    assert router.provider_id == "router:advanced-v1"


def test_router_does_not_hide_validation_failure() -> None:
    primary = Provider("primary", ValidationError("bad request"))
    fallback = Provider("fallback", StructuredModelResponse({}, 0, 0, 0))
    router = VersionedLanguageModelRouter(
        "v1",
        (
            LanguageModelRoute("one", primary, frozenset({"document.extract"})),
            LanguageModelRoute("two", fallback, frozenset({"document.extract"})),
        ),
    )

    with pytest.raises(ValidationError, match="bad request"):
        asyncio.run(router.complete(request()))
    assert fallback.calls == 0


def test_router_requires_enabled_matching_route() -> None:
    provider = Provider("provider", StructuredModelResponse({}, 0, 0, 0))
    router = VersionedLanguageModelRouter(
        "v1",
        (LanguageModelRoute("disabled", provider, frozenset({"other"}), enabled=False),),
    )

    with pytest.raises(CapabilityDisabledError):
        asyncio.run(router.complete(request()))


@pytest.mark.parametrize(
    "build",
    [
        lambda: VersionedLanguageModelRouter("", ()),
        lambda: VersionedLanguageModelRouter("v1", ()),
        lambda: VersionedLanguageModelRouter(
            "v1",
            (
                LanguageModelRoute("same", Provider("a", ValidationError()), frozenset({"x"})),
                LanguageModelRoute("same", Provider("b", ValidationError()), frozenset({"x"})),
            ),
        ),
    ],
)
def test_router_rejects_invalid_configuration(build) -> None:
    with pytest.raises(ValidationError):
        build()


@dataclass
class ChatProvider:
    provider_id: str
    outcome: ChatModelResponse | Exception
    calls: int = 0

    async def complete_chat(self, request: ChatModelRequest) -> ChatModelResponse:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_chat_router_falls_back_to_the_next_free_provider() -> None:
    first = ChatProvider("groq", ExternalServiceUnavailableError("limited"))
    second = ChatProvider("cloudflare", ChatModelResponse("ok", 1, 1))
    router = VersionedChatModelRouter(
        "chat-v1",
        (ChatModelRoute("groq", first), ChatModelRoute("cloudflare", second)),
    )
    request_ = ChatModelRequest("system", (ChatMessage(ChatRole.USER, "hello"),), 100)

    response = asyncio.run(router.complete_chat(request_))

    assert response.text == "ok"
    assert (first.calls, second.calls) == (1, 1)
    assert router.provider_id == "chat-router:chat-v1"


def test_chat_router_requires_enabled_routes() -> None:
    provider = ChatProvider("groq", ChatModelResponse("ok", 0, 0))
    router = VersionedChatModelRouter("chat-v1", (ChatModelRoute("groq", provider, enabled=False),))

    with pytest.raises(CapabilityDisabledError):
        asyncio.run(
            router.complete_chat(
                ChatModelRequest("system", (ChatMessage(ChatRole.USER, "hello"),), 100)
            )
        )
