from __future__ import annotations

from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.application.media_actions import MediaAction
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId
from diva.interfaces.telegram.callback_codec import (
    TELEGRAM_CALLBACK_LIMIT,
    CallbackAction,
    MediaCallback,
    OperationCallback,
    decode_callback,
    decode_media_callback,
    encode_callback,
    encode_media_callback,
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


@given(st.uuids(version=4), st.sampled_from(list(MediaAction)))
def test_media_callback_round_trip_stays_within_telegram_limit(
    value: UUID, action: MediaAction
) -> None:
    callback = MediaCallback(action, ArtifactId(value))
    encoded = encode_media_callback(callback)
    assert len(encoded.encode()) <= TELEGRAM_CALLBACK_LIMIT
    assert decode_media_callback(encoded) == callback


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "m:2:vc:AAAAAAAAAAAAAAAAAAAAAA",
        "m:1:unknown:AAAAAAAAAAAAAAAAAAAAAA",
        "m:1:vc:not-base64!",
        "m:1:vc:AAAA",
        "x" * 65,
    ],
)
def test_media_callback_rejects_malformed_payload(payload: str) -> None:
    with pytest.raises(ValidationError):
        decode_media_callback(payload)
