"""Cloudflare Workers AI adapter for bounded FLUX image generation."""

from __future__ import annotations

import base64
import binascii
import json

import aiohttp

from diva.core.errors import (
    ExternalServiceUnavailableError,
    LimitExceededError,
    ValidationError,
)
from diva.intelligence.image_ai import ImageAIRequest, ImageAIResponse, ImageAITask


class CloudflareImageProvider:
    provider_id = "cloudflare-workers-ai"

    def __init__(
        self,
        api_token: str,
        account_id: str,
        *,
        model: str = "@cf/black-forest-labs/flux-1-schnell",
        base_url: str = "https://api.cloudflare.com/client/v4/accounts",
        timeout_seconds: int = 180,
        max_response_bytes: int = 30 * 1024 * 1024,
        cost_microunits_per_image: int = 652,
        proxy_url: str | None = None,
        max_attempts: int = 2,
    ) -> None:
        values = (api_token.strip(), account_id.strip(), model.strip(), base_url.strip())
        if any(not value for value in values):
            raise ValueError("Cloudflare image configuration must not be empty")
        if (
            timeout_seconds <= 0
            or max_response_bytes <= 0
            or cost_microunits_per_image < 0
            or max_attempts <= 0
        ):
            raise ValueError("Cloudflare image limits and cost must be valid")
        self._api_token, self._account_id, self._model, base_url = values
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._cost = cost_microunits_per_image
        self._proxy_url = proxy_url
        self._max_attempts = max_attempts

    def __repr__(self) -> str:
        return (
            "CloudflareImageProvider("
            f"account_id=<configured>, model={self._model!r}, api_token=<configured>)"
        )

    async def process(self, request: ImageAIRequest) -> ImageAIResponse:
        if request.task is not ImageAITask.GENERATE:
            raise ValidationError("Cloudflare FLUX route supports image generation only")
        endpoint = f"{self._base_url}/{self._account_id}/ai/run/{self._model}"
        try:
            async with aiohttp.ClientSession(timeout=self._timeout) as session:
                for attempt in range(self._max_attempts):
                    async with session.post(
                        endpoint,
                        json={"prompt": request.prompt, "steps": 4},
                        headers={"Authorization": f"Bearer {self._api_token}"},
                        proxy=self._proxy_url,
                    ) as response:
                        payload = await _read_bounded(response, self._max_response_bytes)
                        if response.status == 400 and _has_retryable_ai_error(payload):
                            if attempt + 1 < self._max_attempts:
                                continue
                            raise ExternalServiceUnavailableError(
                                "Cloudflare image moderation produced an unstable result"
                            )
                        if response.status == 429 or response.status >= 500:
                            raise ExternalServiceUnavailableError(
                                "Cloudflare image generation is temporarily unavailable"
                            )
                        if response.status >= 400:
                            raise ValidationError("Cloudflare rejected the image request")
                        break
                else:
                    raise ExternalServiceUnavailableError(
                        "Cloudflare image generation attempts were exhausted"
                    )
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError(
                "Cloudflare image generation request failed"
            ) from error
        try:
            root = json.loads(payload)
            encoded = root["result"]["image"]
            if not isinstance(encoded, str):
                raise TypeError
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, json.JSONDecodeError, KeyError, TypeError) as error:
            raise ExternalServiceUnavailableError(
                "Cloudflare returned an invalid image response"
            ) from error
        if not content:
            raise ExternalServiceUnavailableError("Cloudflare returned an empty image")
        return ImageAIResponse(
            content,
            "image/jpeg",
            self.provider_id,
            self._model,
            1,
            1,
            self._cost,
        )


def _has_retryable_ai_error(payload: bytes) -> bool:
    try:
        root = json.loads(payload)
    except json.JSONDecodeError:
        return False
    errors = root.get("errors") if isinstance(root, dict) else None
    if not isinstance(errors, list):
        return False
    return any(isinstance(error, dict) and error.get("code") == 8007 for error in errors)


async def _read_bounded(response: aiohttp.ClientResponse, limit: int) -> bytes:
    if response.content_length is not None and response.content_length > limit:
        raise LimitExceededError("Cloudflare image response is too large")
    payload = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        payload.extend(chunk)
        if len(payload) > limit:
            raise LimitExceededError("Cloudflare image response is too large")
    return bytes(payload)
