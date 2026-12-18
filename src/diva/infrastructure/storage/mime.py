"""Small deterministic magic-byte detector for supported MVP formats."""

from __future__ import annotations

import unicodedata

from diva.core.errors import ValidationError


class MagicMimeDetector:
    def detect(self, header: bytes) -> str:
        if not header:
            raise ValidationError("cannot detect MIME type from empty content")
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if header.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if header.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if header.startswith(b"%PDF-"):
            return "application/pdf"
        if header.startswith(b"PK\x03\x04"):
            return "application/zip"
        if header.startswith(b"fLaC"):
            return "audio/flac"
        if header.startswith(b"OggS"):
            if b"OpusHead" in header or b"\x01vorbis" in header:
                return "audio/ogg"
            return "application/ogg"
        if header.startswith(b"ID3") or _has_mp3_frame_sync(header):
            return "audio/mpeg"
        if len(header) >= 12 and header.startswith(b"RIFF"):
            kind = header[8:12]
            if kind == b"WAVE":
                return "audio/wav"
            if kind == b"WEBP":
                return "image/webp"
            if kind == b"AVI ":
                return "video/x-msvideo"
        if len(header) >= 12 and header[4:8] == b"ftyp":
            brand = header[8:12]
            if brand in {b"M4A ", b"M4B ", b"M4P "}:
                return "audio/mp4"
            if brand == b"qt  ":
                return "video/quicktime"
            return "video/mp4"
        if header.startswith(b"\x1aE\xdf\xa3"):
            if b"webm" in header[:512].lower():
                return "video/webm"
            return "video/x-matroska"
        if _looks_like_text(header):
            return "text/plain"
        return "application/octet-stream"


def _has_mp3_frame_sync(header: bytes) -> bool:
    return len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0


def _looks_like_text(header: bytes) -> bool:
    if b"\x00" in header:
        return False
    try:
        text = header.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return all(
        character.isprintable() or character.isspace() or unicodedata.category(character) == "Cf"
        for character in text
    )
