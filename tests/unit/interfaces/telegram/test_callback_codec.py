from __future__ import annotations

from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.application.media_actions import MediaAction
from diva.core.errors import ValidationError
from diva.core.identifiers import ArtifactId, OperationId, TranscriptId
from diva.intelligence.durable_advanced import AdvancedTask
from diva.intelligence.exports import TranscriptExportFormat
from diva.interfaces.telegram.callback_codec import (
    TELEGRAM_CALLBACK_LIMIT,
    AdvancedCallback,
    CallbackAction,
    KnowledgeCallback,
    KnowledgeCallbackAction,
    MediaCallback,
    OperationCallback,
    TranscriptionCallback,
    decode_advanced_callback,
    decode_callback,
    decode_knowledge_callback,
    decode_media_callback,
    decode_transcription_callback,
    encode_advanced_callback,
    encode_callback,
    encode_knowledge_callback,
    encode_media_callback,
    encode_transcription_callback,
)


@given(st.uuids(version=4), st.sampled_from(list(AdvancedTask)))
def test_advanced_callback_round_trip(value: UUID, task: AdvancedTask) -> None:
    callback = AdvancedCallback(task, ArtifactId(value))
    assert decode_advanced_callback(encode_advanced_callback(callback)) == callback


@given(st.uuids(version=4), st.sampled_from(list(KnowledgeCallbackAction)))
def test_knowledge_callback_round_trip(value: UUID, action: KnowledgeCallbackAction) -> None:
    callback = KnowledgeCallback(action, TranscriptId(value))
    assert decode_knowledge_callback(encode_knowledge_callback(callback)) == callback


@pytest.mark.parametrize("decoder", [decode_advanced_callback, decode_knowledge_callback])
@pytest.mark.parametrize("payload", ["", "x" * 65, "a:1:bad:not-base64!", "k:1:q:AAAA"])
def test_ai_callbacks_reject_malformed_payload(decoder, payload: str) -> None:
    with pytest.raises(ValidationError):
        decoder(payload)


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


@given(st.uuids(version=4), st.sampled_from(list(TranscriptExportFormat)))
def test_transcription_callback_round_trip_stays_within_limit(
    value: UUID,
    output: TranscriptExportFormat,
) -> None:
    callback = TranscriptionCallback(output, ArtifactId(value))
    encoded = encode_transcription_callback(callback)
    assert len(encoded.encode()) <= TELEGRAM_CALLBACK_LIMIT
    assert decode_transcription_callback(encoded) == callback


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "t:2:txt:AAAAAAAAAAAAAAAAAAAAAA",
        "t:1:unknown:AAAAAAAAAAAAAAAAAAAAAA",
        "t:1:txt:not-base64!",
        "t:1:txt:AAAA",
        "x" * 65,
    ],
)
def test_transcription_callback_rejects_malformed_payload(payload: str) -> None:
    with pytest.raises(ValidationError):
        decode_transcription_callback(payload)
