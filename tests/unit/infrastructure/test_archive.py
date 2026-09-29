from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.infrastructure.archive import validate_zip_archive


def _archive(path: Path, entries: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return path


def test_safe_docx_archive_is_accepted(tmp_path: Path) -> None:
    path = _archive(tmp_path / "safe.docx", {"word/document.xml": "<document/>"})

    names = validate_zip_archive(
        path,
        max_entries=10,
        max_uncompressed_bytes=1_000,
        required_entry="word/document.xml",
    )

    assert names == frozenset({"word/document.xml"})


def test_archive_rejects_entry_count_and_expansion(tmp_path: Path) -> None:
    path = _archive(
        tmp_path / "large.docx",
        {"word/document.xml": "x" * 100, "word/styles.xml": "style"},
    )

    with pytest.raises(LimitExceededError, match="entry count"):
        validate_zip_archive(path, max_entries=1, max_uncompressed_bytes=1_000)
    with pytest.raises(LimitExceededError, match="expansion"):
        validate_zip_archive(path, max_entries=10, max_uncompressed_bytes=50)


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/windows", "safe/../../escape"])
def test_archive_rejects_unsafe_paths(tmp_path: Path, name: str) -> None:
    path = _archive(tmp_path / "unsafe.zip", {name: "content"})

    with pytest.raises(UnsupportedInputError, match="unsafe entry"):
        validate_zip_archive(path, max_entries=10, max_uncompressed_bytes=1_000)


def test_archive_rejects_symbolic_links_missing_body_and_corruption(tmp_path: Path) -> None:
    symlink = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink, "w") as archive:
        entry = zipfile.ZipInfo("word/document.xml")
        entry.create_system = 3
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(entry, "../../target")
    with pytest.raises(UnsupportedInputError, match="symbolic link"):
        validate_zip_archive(symlink, max_entries=10, max_uncompressed_bytes=1_000)

    missing = _archive(tmp_path / "missing.docx", {"other.xml": "<other/>"})
    with pytest.raises(UnsupportedInputError, match="document body"):
        validate_zip_archive(
            missing,
            max_entries=10,
            max_uncompressed_bytes=1_000,
            required_entry="word/document.xml",
        )

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not-a-zip")
    with pytest.raises(UnsupportedInputError, match="corrupt"):
        validate_zip_archive(corrupt, max_entries=10, max_uncompressed_bytes=1_000)


@pytest.mark.parametrize("entries,bytes_", [(0, 1), (1, 0)])
def test_archive_validates_limits(tmp_path: Path, entries: int, bytes_: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        validate_zip_archive(
            tmp_path / "unused.zip",
            max_entries=entries,
            max_uncompressed_bytes=bytes_,
        )
