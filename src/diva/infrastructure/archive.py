"""Bounded ZIP validation shared by document adapters."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path, PurePosixPath

from diva.core.errors import LimitExceededError, UnsupportedInputError


def validate_zip_archive(
    path: Path,
    *,
    max_entries: int,
    max_uncompressed_bytes: int,
    required_entry: str | None = None,
) -> frozenset[str]:
    """Reject encrypted, traversing or expansion-heavy archives before a parser opens them."""

    if max_entries <= 0 or max_uncompressed_bytes <= 0:
        raise ValueError("ZIP safety limits must be positive")
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
    except (OSError, zipfile.BadZipFile) as error:
        raise UnsupportedInputError("ZIP package is corrupt") from error
    if len(entries) > max_entries:
        raise LimitExceededError("ZIP entry count exceeds configured limit")
    names: set[str] = set()
    total = 0
    for entry in entries:
        name = entry.filename
        normalized = PurePosixPath(name.replace("\\", "/"))
        if (
            not name
            or "\x00" in name
            or normalized.is_absolute()
            or (normalized.parts and normalized.parts[0].endswith(":"))
            or any(part in {"", ".", ".."} for part in normalized.parts)
        ):
            raise UnsupportedInputError("ZIP package contains an unsafe entry path")
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise UnsupportedInputError("ZIP package contains a symbolic link")
        if entry.flag_bits & 0x1:
            raise UnsupportedInputError("encrypted ZIP entries are not supported")
        total += entry.file_size
        if total > max_uncompressed_bytes:
            raise LimitExceededError("ZIP expansion exceeds configured byte limit")
        names.add(name)
    if required_entry is not None and required_entry not in names:
        raise UnsupportedInputError("DOCX package has no document body")
    return frozenset(names)
