from __future__ import annotations

import pytest

from diva.core.errors import ValidationError
from diva.infrastructure.storage.mime import MagicMimeDetector


@pytest.mark.parametrize(
    ("header", "mime_type"),
    [
        (b"\x89PNG\r\n\x1a\nrest", "image/png"),
        (b"\xff\xd8\xffrest", "image/jpeg"),
        (b"GIF87arest", "image/gif"),
        (b"GIF89arest", "image/gif"),
        (b"%PDF-1.7", "application/pdf"),
        (b"PK\x03\x04rest", "application/zip"),
        (b"fLaCrest", "audio/flac"),
        (b"OggSrest", "application/ogg"),
        (b"OggS0000OpusHead", "audio/ogg"),
        (b"OggS0000\x01vorbis", "audio/ogg"),
        (b"ID3rest", "audio/mpeg"),
        (b"\xff\xfbrest", "audio/mpeg"),
        (b"RIFF1234WAVErest", "audio/wav"),
        (b"RIFF1234WEBPrest", "image/webp"),
        (b"RIFF1234AVI rest", "video/x-msvideo"),
        (b"1234ftypisomrest", "video/mp4"),
        (b"1234ftypM4A rest", "audio/mp4"),
        (b"1234ftypqt  rest", "video/quicktime"),
        (b"\x1aE\xdf\xa3rest", "video/x-matroska"),
        (b"\x1aE\xdf\xa3doctypewebm", "video/webm"),
        ("Простой текст\n".encode(), "text/plain"),
        (b"\x00\x01\x02", "application/octet-stream"),
        (b"\xff\x01", "application/octet-stream"),
        (b"RIFFshort", "text/plain"),
    ],
)
def test_detects_supported_magic_bytes(header: bytes, mime_type: str) -> None:
    assert MagicMimeDetector().detect(header) == mime_type


def test_rejects_empty_header() -> None:
    with pytest.raises(ValidationError, match="empty"):
        MagicMimeDetector().detect(b"")


def test_detects_utf8_subtitle_text_with_non_breaking_spaces() -> None:
    subtitle = (
        "1\n00:00:01,000 --> 00:00:02,000\nFirst subtitle line\u00a0with a non-breaking space\n"
    ).encode()

    assert MagicMimeDetector().detect(subtitle) == "text/plain"


def test_detects_utf8_comment_text_with_emoji_joiner() -> None:
    comments = "Viewer\nThank you for the video 👨\u200d👩\u200d👧\u200d👦\n".encode()

    assert MagicMimeDetector().detect(comments) == "text/plain"


def test_rejects_text_with_binary_control_character() -> None:
    content = "visible\u0001hidden".encode()

    assert MagicMimeDetector().detect(content) == "application/octet-stream"
