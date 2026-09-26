"""Structured-output adapter for OpenAI-compatible Chat Completions APIs."""

from __future__ import annotations

import json
import math

import aiohttp

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
)
from diva.intelligence.chat import ChatModelRequest, ChatModelResponse
from diva.intelligence.language import StructuredModelRequest, StructuredModelResponse


class OpenAICompatibleChatModel:
    """Plain conversational adapter for OpenAI-compatible Chat Completions APIs."""

    def __init__(
        self,
        api_key: str,
        *,
        provider_id: str,
        endpoint: str,
        model: str,
        timeout_seconds: int = 60,
        max_response_bytes: int = 2 * 1024 * 1024,
        proxy_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        values = (api_key.strip(), provider_id.strip(), endpoint.strip(), model.strip())
        if any(not value for value in values):
            raise ValueError("compatible chat model configuration must not be empty")
        if timeout_seconds <= 0 or max_response_bytes <= 0:
            raise ValueError("compatible chat model limits must be positive")
        self._api_key, self._provider_id, self._endpoint, self._model = values
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._proxy_url = proxy_url
        self._reasoning_effort = reasoning_effort.strip() if reasoning_effort is not None else None
        if reasoning_effort is not None and not self._reasoning_effort:
            raise ValueError("chat reasoning effort must not be empty")

    @property
    def provider_id(self) -> str:
        return self._provider_id

    async def complete_chat(self, request: ChatModelRequest) -> ChatModelResponse:
        messages = [{"role": "system", "content": request.system_instructions}]
        messages.extend(
            {"role": message.role.value, "content": message.text} for message in request.messages
        )
        body = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.6,
            "max_tokens": request.max_output_tokens,
        }
        if self._reasoning_effort is not None:
            body["reasoning_effort"] = self._reasoning_effort
        try:
            async with (
                aiohttp.ClientSession(timeout=self._timeout) as session,
                session.post(
                    self._endpoint,
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "User-Agent": "Diva_Ai/1.0",
                    },
                    proxy=self._proxy_url,
                ) as response,
            ):
                payload = await _read_bounded(response, self._max_response_bytes)
                if response.status == 429 or response.status >= 500:
                    raise ExternalServiceUnavailableError(
                        f"{self._provider_id} chat model is temporarily unavailable"
                    )
                if response.status >= 400:
                    raise ExternalServiceUnavailableError(
                        f"{self._provider_id} rejected the chat request"
                    )
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError(
                f"{self._provider_id} chat model request failed"
            ) from error
        return self._parse_chat(payload)

    def _parse_chat(self, payload: bytes) -> ChatModelResponse:
        try:
            root = json.loads(payload)
            content = root["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise TypeError
            usage = root.get("usage") or {}
            if not isinstance(usage, dict):
                raise TypeError
            input_tokens = _nonnegative_integer(usage.get("prompt_tokens", 0))
            output_tokens = _nonnegative_integer(usage.get("completion_tokens", 0))
            return ChatModelResponse(content, input_tokens, output_tokens)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as error:
            raise ExternalServiceUnavailableError(
                f"{self._provider_id} returned an invalid chat response"
            ) from error


class OpenAICompatibleStructuredLanguageModel:
    """Call Gemini, Groq or Workers AI through their compatible chat endpoint."""

    def __init__(
        self,
        api_key: str,
        *,
        provider_id: str,
        endpoint: str,
        model: str,
        timeout_seconds: int = 180,
        max_response_bytes: int = 10 * 1024 * 1024,
        input_microunits_per_million_tokens: int = 0,
        output_microunits_per_million_tokens: int = 0,
        proxy_url: str | None = None,
        strict_schema: bool = True,
        reasoning_effort: str | None = None,
    ) -> None:
        values = (api_key.strip(), provider_id.strip(), endpoint.strip(), model.strip())
        if any(not value for value in values):
            raise ValueError("compatible language model configuration must not be empty")
        if timeout_seconds <= 0 or max_response_bytes <= 0:
            raise ValueError("compatible language model limits must be positive")
        if input_microunits_per_million_tokens < 0 or output_microunits_per_million_tokens < 0:
            raise ValueError("compatible language model prices must not be negative")
        if reasoning_effort is not None and not reasoning_effort.strip():
            raise ValueError("reasoning effort must not be empty")
        self._api_key, self._provider_id, self._endpoint, self._model = values
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._input_price = input_microunits_per_million_tokens
        self._output_price = output_microunits_per_million_tokens
        self._proxy_url = proxy_url
        self._strict_schema = strict_schema
        self._reasoning_effort = reasoning_effort.strip() if reasoning_effort is not None else None

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def __repr__(self) -> str:
        return (
            "OpenAICompatibleStructuredLanguageModel("
            f"provider_id={self._provider_id!r}, endpoint={self._endpoint!r}, "
            "api_key=<configured>)"
        )

    async def complete(self, request: StructuredModelRequest) -> StructuredModelResponse:
        schema = dict(request.schema)
        schema_json = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
        system_instructions = (
            f"{request.system_instructions}\n"
            "Return only one JSON object that matches this exact JSON Schema. "
            "Do not add markdown, commentary, or reasoning outside the JSON object: "
            f"{schema_json}"
        )
        body: dict[str, object] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_instructions},
                {"role": "user", "content": request.input_json},
            ],
            "temperature": 0,
            "max_tokens": request.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "strict": self._strict_schema,
                    "schema": schema,
                },
            },
        }
        if self._reasoning_effort is not None:
            body["reasoning"] = {"effort": self._reasoning_effort, "exclude": True}
        try:
            async with (
                aiohttp.ClientSession(timeout=self._timeout) as session,
                session.post(
                    self._endpoint,
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "User-Agent": "Diva_Ai/1.0",
                    },
                    proxy=self._proxy_url,
                ) as response,
            ):
                payload = await _read_bounded(response, self._max_response_bytes)
                if response.status == 429 or response.status >= 500:
                    raise ExternalServiceUnavailableError(
                        f"{self._provider_id} language model is temporarily unavailable"
                    )
                if response.status >= 400:
                    raise ExternalServiceUnavailableError(
                        f"{self._provider_id} rejected the language model request"
                    )
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError(
                f"{self._provider_id} language model request failed"
            ) from error
        return self._parse(payload)

    def _parse(self, payload: bytes) -> StructuredModelResponse:
        try:
            root = json.loads(payload)
            content = root["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError
            data = json.loads(content)
            if not isinstance(data, dict):
                raise TypeError
            usage = root.get("usage") or {}
            if not isinstance(usage, dict):
                raise TypeError
            input_tokens = _nonnegative_integer(usage.get("prompt_tokens", 0))
            output_tokens = _nonnegative_integer(usage.get("completion_tokens", 0))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as error:
            raise ExternalServiceUnavailableError(
                f"{self._provider_id} returned an invalid structured response"
            ) from error
        cost = math.ceil(
            (input_tokens * self._input_price + output_tokens * self._output_price) / 1_000_000
        )
        return StructuredModelResponse(data, input_tokens, output_tokens, cost)


async def _read_bounded(response: aiohttp.ClientResponse, limit: int) -> bytes:
    if response.content_length is not None and response.content_length > limit:
        raise LimitExceededError("language model response is too large")
    payload = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        payload.extend(chunk)
        if len(payload) > limit:
            raise LimitExceededError("language model response is too large")
    return bytes(payload)


def _nonnegative_integer(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise TypeError
    return value
