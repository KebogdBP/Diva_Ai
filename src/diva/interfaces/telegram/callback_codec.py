"""Compact, validated Telegram callback payloads."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from diva.core.errors import ValidationError
from diva.core.identifiers import OperationId

TELEGRAM_CALLBACK_LIMIT = 64
_VERSION = "1"


class CallbackAction(StrEnum):
    CANCEL = "c"


@dataclass(frozen=True, slots=True)
class OperationCallback:
    action: CallbackAction
    operation_id: OperationId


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
