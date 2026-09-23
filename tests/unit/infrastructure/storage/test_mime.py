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
        (b"ID3rest", "audio/mpeg"),
        (b"\xff\xfbrest", "audio/mpeg"),
        (b"RIFF1234WAVErest", "audio/wav"),
        (b"RIFF1234WEBPrest", "image/webp"),
        (b"RIFF1234AVI rest", "video/x-msvideo"),
        (b"1234ftypisomrest", "video/mp4"),
        (b"\x1aE\xdf\xa3rest", "video/x-matroska"),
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
