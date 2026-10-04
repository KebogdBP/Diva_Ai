# ruff: noqa: RUF001

from __future__ import annotations

import asyncio
import json

import pytest

from diva.core.errors import LimitExceededError, ValidationError
from diva.intelligence.comment_translation import CommentTranslationService
from diva.intelligence.language import ModelBudget, StructuredModelResponse
from diva.intelligence.url_content import PlatformComments


class Provider:
    provider_id = "test-provider"

    def __init__(self) -> None:
        self.requests = []

    async def complete(self, request):
        self.requests.append(request)
        payload = json.loads(request.input_json)
        return StructuredModelResponse(
            {
                "translations": [
                    {"id": item["id"], "text": f"Перевод: {item['text']}"}
                    for item in payload["comments"]
                ]
            },
            10,
            5,
            1,
        )


def test_translates_comment_bodies_and_preserves_metadata() -> None:
    provider = Provider()
    service = CommentTranslationService(provider, model="test-model")
    source = PlatformComments(
        "Alice · 👍 12\nGreat video! 😊\n\n---\n\nBob\nAlready русский".encode(),
    )

    result = asyncio.run(service.translate(source))

    assert result.filename == "comments-ru.txt"
    assert result.content.decode() == (
        "Alice · 👍 12\nПеревод: Great video! 😊\n\n---\n\nBob\nПеревод: Already русский\n"
    )
    assert len(provider.requests) == 1
    assert provider.requests[0].task == "comments.translate"
    assert provider.requests[0].model == "test-model"


def test_splits_large_exports_into_bounded_requests() -> None:
    provider = Provider()
    service = CommentTranslationService(
        provider,
        model="test-model",
        budget=ModelBudget(100, 100, 10, 100),
    )
    source = PlatformComments(b"A\nFirst short comment\n\n---\n\nB\nSecond short comment")

    result = asyncio.run(service.translate(source))

    assert result.filename == "comments-ru.txt"
    assert len(provider.requests) == 2


def test_rejects_invalid_export_and_mismatched_response() -> None:
    provider = Provider()
    service = CommentTranslationService(provider, model="test-model")
    with pytest.raises(ValidationError):
        asyncio.run(service.translate(PlatformComments(b"missing body")))

    async def mismatched(_request):
        return StructuredModelResponse({"translations": [{"id": 9, "text": "Нет"}]}, 0, 0, 0)

    provider.complete = mismatched  # type: ignore[method-assign]
    with pytest.raises(ValidationError):
        asyncio.run(service.translate(PlatformComments(b"A\nHello")))


def test_enforces_call_budget_before_contacting_provider() -> None:
    provider = Provider()
    service = CommentTranslationService(
        provider,
        model="test-model",
        budget=ModelBudget(85, 100, 1, 100),
    )
    source = PlatformComments(b"A\nFirst comment\n\n---\n\nB\nSecond comment")

    with pytest.raises(LimitExceededError):
        asyncio.run(service.translate(source))
    assert not provider.requests
