"""Replicate official-model adapter for generation and natural-language image edits."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Mapping

import aiohttp

from diva.core.errors import ExternalServiceUnavailableError, LimitExceededError, ValidationError
from diva.intelligence.image_ai import ImageAIRequest, ImageAIResponse, ImageAITask


class ReplicateImageProvider:
    provider_id = "replicate"

    def __init__(
        self,
        api_token: str,
        *,
        base_url: str = "https://api.replicate.com/v1",
        generation_model: str = "black-forest-labs/flux-schnell",
        edit_model: str = "google/nano-banana",
        timeout_seconds: int = 10 * 60,
        max_response_bytes: int = 30 * 1024 * 1024,
        poll_interval_seconds: float = 1.0,
        max_poll_attempts: int = 60,
        cost_microunits_per_image: int = 40_000,
        proxy_url: str | None = None,
    ) -> None:
        values = (api_token.strip(), base_url.strip(), generation_model.strip(), edit_model.strip())
        if any(not value for value in values):
            raise ValueError("Replicate configuration must not be empty")
        if (
            timeout_seconds <= 0
            or max_response_bytes <= 0
            or poll_interval_seconds <= 0
            or max_poll_attempts <= 0
            or cost_microunits_per_image < 0
        ):
            raise ValueError("Replicate limits and cost must be valid")
        self._api_token, base_url, self._generation_model, self._edit_model = values
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._poll_interval_seconds = poll_interval_seconds
        self._max_poll_attempts = max_poll_attempts
        self._cost = cost_microunits_per_image
        self._proxy_url = proxy_url

    def __repr__(self) -> str:
        return f"ReplicateImageProvider(base_url={self._base_url!r}, api_token=<configured>)"

    async def process(self, request: ImageAIRequest) -> ImageAIResponse:
        model = self._generation_model if request.task is ImageAITask.GENERATE else self._edit_model
        endpoint = f"{self._base_url}/models/{model}/predictions"
        body = {"input": _input(request)}
        headers = {
            "Authorization": f"Bearer {self._api_token}",
            "Prefer": "wait=60",
            "User-Agent": "Diva_Ai/1.0",
        }
        try:
            async with aiohttp.ClientSession(timeout=self._timeout) as session:
                prediction = await self._json_request(
                    session,
                    "POST",
                    endpoint,
                    headers=headers,
                    body=body,
                )
                prediction = await self._wait(session, prediction, headers)
                output_url = _output_url(prediction)
                async with session.get(output_url, proxy=self._proxy_url) as response:
                    content = await _read_bounded(response, self._max_response_bytes)
                    if response.status == 429 or response.status >= 500:
                        raise ExternalServiceUnavailableError(
                            "Replicate image output is temporarily unavailable"
                        )
                    if response.status >= 400:
                        raise ValidationError("Replicate image output could not be downloaded")
                    mime_type = response.headers.get("Content-Type", "image/png").split(";", 1)[0]
        except (TimeoutError, aiohttp.ClientError) as error:
            raise ExternalServiceUnavailableError("Replicate image request failed") from error
        if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise ExternalServiceUnavailableError("Replicate returned an unsupported image type")
        return ImageAIResponse(content, mime_type, self.provider_id, model, 1, 1, self._cost)

    async def _wait(
        self,
        session: aiohttp.ClientSession,
        prediction: Mapping[str, object],
        headers: Mapping[str, str],
    ) -> Mapping[str, object]:
        for _ in range(self._max_poll_attempts):
            status = prediction.get("status")
            if status in {"succeeded", "successful"}:
                return prediction
            if status in {"failed", "canceled"}:
                raise ValidationError("Replicate could not complete the image request")
            get_url = _prediction_get_url(prediction)
            await asyncio.sleep(self._poll_interval_seconds)
            prediction = await self._json_request(
                session,
                "GET",
                get_url,
                headers=headers,
            )
        raise ExternalServiceUnavailableError("Replicate image prediction timed out")

    async def _json_request(
        self,
        session: aiohttp.ClientSession,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        async with session.request(
            method,
            url,
            json=body,
            headers=headers,
            proxy=self._proxy_url,
        ) as response:
            payload = await _read_bounded(response, self._max_response_bytes)
            if response.status == 429 or response.status >= 500:
                raise ExternalServiceUnavailableError(
                    "Replicate image service is temporarily unavailable"
                )
            if response.status >= 400:
                raise ValidationError("Replicate rejected the image request")
        try:
            value = json.loads(payload)
        except json.JSONDecodeError as error:
            raise ExternalServiceUnavailableError("Replicate returned invalid JSON") from error
        if not isinstance(value, dict):
            raise ExternalServiceUnavailableError("Replicate returned an invalid prediction")
        return value


def _input(request: ImageAIRequest) -> dict[str, object]:
    prompt = request.prompt
    if request.task is ImageAITask.UPSCALE:
        prompt = (
            f"Upscale this image and restore fine detail without changing its content. {prompt}"
        )
    elif request.task is ImageAITask.REMOVE_BACKGROUND:
        prompt = f"Remove the background and return the subject on transparency. {prompt}"
    value: dict[str, object] = {"prompt": prompt, "output_format": "png"}
    if request.input_image is not None and request.input_mime_type is not None:
        encoded = base64.b64encode(request.input_image).decode("ascii")
        value["image_input"] = [f"data:{request.input_mime_type};base64,{encoded}"]
    return value


def _prediction_get_url(prediction: Mapping[str, object]) -> str:
    urls = prediction.get("urls")
    get_url = urls.get("get") if isinstance(urls, dict) else None
    if not isinstance(get_url, str):
        raise ExternalServiceUnavailableError("Replicate prediction has no status URL")
    return get_url


def _output_url(prediction: Mapping[str, object]) -> str:
    output = prediction.get("output")
    if isinstance(output, str) and output.startswith(("http://", "https://")):
        return output
    if isinstance(output, list) and output and isinstance(output[0], str):
        return output[0]
    raise ExternalServiceUnavailableError("Replicate prediction has no image output")


async def _read_bounded(response: aiohttp.ClientResponse, limit: int) -> bytes:
    if response.content_length is not None and response.content_length > limit:
        raise LimitExceededError("Replicate response is too large")
    payload = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        payload.extend(chunk)
        if len(payload) > limit:
            raise LimitExceededError("Replicate response is too large")
    return bytes(payload)
