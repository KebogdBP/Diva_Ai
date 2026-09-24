"""OpenAI Image API adapter based on the current official Image API contract."""

from __future__ import annotations

import base64
import binascii
import json

import aiohttp

from diva.core.errors import ExternalServiceUnavailableError, LimitExceededError, ValidationError
from diva.intelligence.image_ai import ImageAIRequest, ImageAIResponse, ImageAITask


class OpenAIImageProvider:
    provider_id = "openai-images"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.openai.com/v1/images",
        timeout_seconds: int = 300,
        max_response_bytes: int = 30 * 1024 * 1024,
        cost_microunits_per_image: int = 100_000,
        proxy_url: str | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("OpenAI API key must not be empty")
        if timeout_seconds <= 0 or max_response_bytes <= 0 or cost_microunits_per_image < 0:
            raise ValueError("OpenAI image limits and cost must be valid")
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._cost = cost_microunits_per_image
        self._proxy_url = proxy_url

    def __repr__(self) -> str:
        return f"OpenAIImageProvider(base_url={self._base_url!r}, api_key=<configured>)"

    async def process(self, request: ImageAIRequest) -> ImageAIResponse:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if request.task is ImageAITask.GENERATE:
            endpoint = f"{self._base_url}/generations"
            body = {
                "model": request.model,
                "prompt": request.prompt,
                "size": request.size,
                "quality": request.quality,
                "n": 1,
            }
            form: aiohttp.FormData | None = None
        else:
            endpoint = f"{self._base_url}/edits"
            form = aiohttp.FormData()
            body = None
            extension = _extension(request.input_mime_type)
            form.add_field("model", request.model)
            form.add_field("prompt", _edit_prompt(request))
            form.add_field("size", request.size)
            form.add_field("quality", request.quality)
            form.add_field("n", "1")
            if request.task is ImageAITask.REMOVE_BACKGROUND:
                form.add_field("background", "transparent")
            form.add_field(
                "image",
                request.input_image,
                filename=f"input.{extension}",
                content_type=request.input_mime_type,
            )
        try:
            async with aiohttp.ClientSession(timeout=self._timeout) as session:
                request_context = (
                    session.post(
                        endpoint,
                        headers=headers,
                        json=body,
                        proxy=self._proxy_url,
                    )
                    if body is not None
                    else session.post(
                        endpoint,
                        headers=headers,
                        data=form,
                        proxy=self._proxy_url,
                    )
                )
                async with request_context as response:
                    payload = await _read_bounded(response, self._max_response_bytes)
                    if response.status == 429 or response.status >= 500:
                        raise ExternalServiceUnavailableError("OpenAI image service is unavailable")
                    if response.status >= 400:
                        raise ValidationError("OpenAI rejected the image request")
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError("OpenAI image request failed") from error
        return self._parse(payload, request.model)

    def _parse(self, payload: bytes, model: str) -> ImageAIResponse:
        try:
            root = json.loads(payload)
            encoded = root["data"][0]["b64_json"]
            if not isinstance(encoded, str):
                raise TypeError
            content = base64.b64decode(encoded, validate=True)
            usage = root.get("usage", {})
            if not isinstance(usage, dict):
                raise TypeError
            input_units = _optional_units(usage.get("input_tokens", 0))
            output_units = _optional_units(usage.get("output_tokens", 0))
        except (binascii.Error, json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            raise ExternalServiceUnavailableError(
                "OpenAI returned an invalid image response"
            ) from error
        return ImageAIResponse(
            content,
            "image/png",
            self.provider_id,
            model,
            input_units,
            output_units,
            self._cost,
        )


def _edit_prompt(request: ImageAIRequest) -> str:
    if request.task is ImageAITask.UPSCALE:
        return f"Upscale and enhance resolution while preserving all content. {request.prompt}"
    if request.task is ImageAITask.REMOVE_BACKGROUND:
        return f"Remove the background and return transparent PNG. {request.prompt}"
    return request.prompt


def _extension(mime_type: str | None) -> str:
    return {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(
        mime_type or "", "png"
    )


def _optional_units(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise TypeError
    return value


async def _read_bounded(response: aiohttp.ClientResponse, limit: int) -> bytes:
    if response.content_length is not None and response.content_length > limit:
        raise LimitExceededError("image provider response is too large")
    payload = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        payload.extend(chunk)
        if len(payload) > limit:
            raise LimitExceededError("image provider response is too large")
    return bytes(payload)
