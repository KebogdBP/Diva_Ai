"""OpenAI Responses API adapter for strict structured language-model output."""

from __future__ import annotations

import json
import math

import aiohttp

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
)
from diva.intelligence.language import StructuredModelRequest, StructuredModelResponse


class OpenAIStructuredLanguageModel:
    provider_id = "openai"

    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str = "https://api.openai.com/v1/responses",
        timeout_seconds: int = 180,
        max_response_bytes: int = 10 * 1024 * 1024,
        input_microunits_per_million_tokens: int = 100_000,
        output_microunits_per_million_tokens: int = 500_000,
        proxy_url: str | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("OpenAI API key must not be empty")
        if timeout_seconds <= 0 or max_response_bytes <= 0:
            raise ValueError("OpenAI response limits must be positive")
        if input_microunits_per_million_tokens < 0:
            raise ValueError("OpenAI input token price must not be negative")
        if output_microunits_per_million_tokens < 0:
            raise ValueError("OpenAI output token price must not be negative")
        self._api_key = api_key.strip()
        self._endpoint = endpoint
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._input_price = input_microunits_per_million_tokens
        self._output_price = output_microunits_per_million_tokens
        self._proxy_url = proxy_url

    def __repr__(self) -> str:
        return f"OpenAIStructuredLanguageModel(endpoint={self._endpoint!r}, api_key=<configured>)"

    async def complete(self, request: StructuredModelRequest) -> StructuredModelResponse:
        body = {
            "model": request.model,
            "instructions": request.system_instructions,
            "input": request.input_json,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": request.schema_name,
                    "strict": True,
                    "schema": dict(request.schema),
                }
            },
        }
        try:
            async with (
                aiohttp.ClientSession(timeout=self._timeout) as session,
                session.post(
                    self._endpoint,
                    json=body,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    proxy=self._proxy_url,
                ) as response,
            ):
                payload = await _read_bounded(response, self._max_response_bytes)
                if response.status == 429 or response.status >= 500:
                    raise ExternalServiceUnavailableError(
                        "OpenAI language model is temporarily unavailable"
                    )
                if response.status >= 400:
                    raise ExternalServiceUnavailableError(
                        "OpenAI rejected the language model request"
                    )
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError("OpenAI language model request failed") from error
        return self._parse(payload)

    def _parse(self, payload: bytes) -> StructuredModelResponse:
        try:
            root = json.loads(payload)
            if root["status"] != "completed":
                raise ValueError
            output_text = root["output_text"]
            usage = root["usage"]
            if not isinstance(output_text, str) or not isinstance(usage, dict):
                raise TypeError
            data = json.loads(output_text)
            if not isinstance(data, dict):
                raise TypeError
            input_tokens = _nonnegative_integer(usage["input_tokens"])
            output_tokens = _nonnegative_integer(usage["output_tokens"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise ExternalServiceUnavailableError(
                "OpenAI returned an invalid structured response"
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
