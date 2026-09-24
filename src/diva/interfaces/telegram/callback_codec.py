"""Compact, validated Telegram callback payloads."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from diva.application.media_actions import MediaAction
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId
from diva.intelligence.exports import TranscriptExportFormat

TELEGRAM_CALLBACK_LIMIT = 64
_VERSION = "1"


class CallbackAction(StrEnum):
    CANCEL = "c"


@dataclass(frozen=True, slots=True)
class OperationCallback:
    action: CallbackAction
    operation_id: OperationId


@dataclass(frozen=True, slots=True)
class MediaCallback:
    action: MediaAction
    artifact_id: ArtifactId


@dataclass(frozen=True, slots=True)
class TranscriptionCallback:
    output: TranscriptExportFormat
    artifact_id: ArtifactId


def encode_callback(callback: OperationCallback) -> str:
    token = base64.urlsafe_b64encode(callback.operation_id.value.bytes).rstrip(b"=").decode("ascii")
    payload = f"d:{_VERSION}:{callback.action.value}:{token}"
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    return payload


def decode_callback(payload: str) -> OperationCallback:
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    parts = payload.split(":")
    if len(parts) != 4 or parts[:2] != ["d", _VERSION]:
        raise ValidationError("callback data has an unsupported format")
    try:
        action = CallbackAction(parts[2])
        raw_id = base64.b64decode(parts[3] + "==", altchars=b"-_", validate=True)
        operation_id = OperationId(UUID(bytes=raw_id))
    except (ValueError, binascii.Error) as error:
        raise ValidationError("callback data is invalid") from error
    return OperationCallback(action, operation_id)


def encode_media_callback(callback: MediaCallback) -> str:
    token = base64.urlsafe_b64encode(callback.artifact_id.value.bytes).rstrip(b"=").decode("ascii")
    payload = f"m:{_VERSION}:{callback.action.value}:{token}"
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    return payload


def decode_media_callback(payload: str) -> MediaCallback:
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    parts = payload.split(":")
    if len(parts) != 4 or parts[:2] != ["m", _VERSION]:
        raise ValidationError("media callback data has an unsupported format")
    try:
        action = MediaAction(parts[2])
        raw_id = base64.b64decode(parts[3] + "==", altchars=b"-_", validate=True)
        artifact_id = ArtifactId(UUID(bytes=raw_id))
    except (ValueError, binascii.Error) as error:
        raise ValidationError("media callback data is invalid") from error
    return MediaCallback(action, artifact_id)


def encode_transcription_callback(callback: TranscriptionCallback) -> str:
    token = base64.urlsafe_b64encode(callback.artifact_id.value.bytes).rstrip(b"=").decode("ascii")
    payload = f"t:{_VERSION}:{callback.output.value}:{token}"
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    return payload


def decode_transcription_callback(payload: str) -> TranscriptionCallback:
    if len(payload.encode("utf-8")) > TELEGRAM_CALLBACK_LIMIT:
        raise ValidationError("callback data exceeds Telegram's limit")
    parts = payload.split(":")
    if len(parts) != 4 or parts[:2] != ["t", _VERSION]:
        raise ValidationError("transcription callback data has an unsupported format")
    try:
        output = TranscriptExportFormat(parts[2])
        raw_id = base64.b64decode(parts[3] + "==", altchars=b"-_", validate=True)
        artifact_id = ArtifactId(UUID(bytes=raw_id))
    except (ValueError, binascii.Error) as error:
        raise ValidationError("transcription callback data is invalid") from error
    return TranscriptionCallback(output, artifact_id)
