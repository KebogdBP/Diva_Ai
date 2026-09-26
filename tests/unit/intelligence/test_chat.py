from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from diva.core.errors import LimitExceededError, ValidationError
from diva.intelligence.chat import (
    ChatMessage,
    ChatModelRequest,
    ChatModelResponse,
    ChatRole,
    DirectChatService,
)


@dataclass
class Provider:
    provider_id: str = "test-chat"
    requests: list[ChatModelRequest] = field(default_factory=list)

    async def complete_chat(self, request: ChatModelRequest) -> ChatModelResponse:
        self.requests.append(request)
        return ChatModelResponse("  Привет! 💜  ", 10, 4)


def test_direct_chat_preserves_recent_context_and_normalizes_answer() -> None:
    provider = Provider()
    service = DirectChatService(provider, max_context_characters=20, max_input_characters=10)
    history = (
        ChatMessage(ChatRole.USER, "too-old-1"),
        ChatMessage(ChatRole.ASSISTANT, "too-old-2"),
        ChatMessage(ChatRole.USER, "recent"),
        ChatMessage(ChatRole.ASSISTANT, "answer"),
    )

    response = asyncio.run(service.answer(history, "next"))

    assert response.text == "Привет! 💜"
    assert [message.text for message in provider.requests[0].messages] == [
        "recent",
        "answer",
        "next",
    ]
    assert "female AI assistant" in provider.requests[0].system_instructions


def test_direct_chat_rejects_empty_and_oversized_prompts() -> None:
    service = DirectChatService(Provider(), max_context_characters=5, max_input_characters=5)

    with pytest.raises(ValidationError):
        asyncio.run(service.answer((), " "))
    with pytest.raises(LimitExceededError):
        asyncio.run(service.answer((), "123456"))


@pytest.mark.parametrize(
    "build",
    [
        lambda: DirectChatService(Provider(), max_context_characters=0),
        lambda: DirectChatService(Provider(), max_context_characters=10, max_input_characters=11),
        lambda: ChatMessage(ChatRole.USER, " "),
        lambda: ChatModelResponse("ok", -1, 0),
        lambda: ChatModelRequest("system", (ChatMessage(ChatRole.ASSISTANT, "x"),), 10),
    ],
)
def test_chat_contracts_reject_invalid_values(build) -> None:
    with pytest.raises((ValueError, ValidationError)):
        build()
