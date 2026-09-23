from __future__ import annotations

from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.core.errors import ValidationError
from diva.core.identifiers import OperationId
from diva.interfaces.telegram.callback_codec import (
    TELEGRAM_CALLBACK_LIMIT,
    CallbackAction,
    OperationCallback,
    decode_callback,
    encode_callback,
)


@given(st.uuids(version=4))
def test_callback_round_trip_stays_within_telegram_limit(value: UUID) -> None:
    callback = OperationCallback(CallbackAction.CANCEL, OperationId(value))

    encoded = encode_callback(callback)

    assert len(encoded.encode()) <= TELEGRAM_CALLBACK_LIMIT
    assert decode_callback(encoded) == callback


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "d:2:c:AAAAAAAAAAAAAAAAAAAAAA",
        "d:1:unknown:AAAAAAAAAAAAAAAAAAAAAA",
        "d:1:c:not-base64!",
        "d:1:c:AAAA",
        "x" * 65,
    ],
)
def test_callback_rejects_malformed_or_unsupported_payload(payload: str) -> None:
    with pytest.raises(ValidationError):
        decode_callback(payload)
