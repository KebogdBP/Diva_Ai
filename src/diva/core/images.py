"""Provider-neutral image metadata and transform values."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from diva.core.errors import ValidationError


class ImageFormat(StrEnum):
    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"

    @property
    def extension(self) -> str:
        return "jpg" if self is ImageFormat.JPEG else self.value

    @property
    def mime_type(self) -> str:
        return f"image/{self.value}"


@dataclass(frozen=True, slots=True)
class ImageInfo:
    width: int
    height: int
    format: str
    mode: str
    frames: int
    has_alpha: bool
    orientation: int | None
    has_color_profile: bool
    metadata_keys: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0 or self.frames <= 0:
            raise ValidationError("image dimensions and frame count must be positive")
        if not self.format.strip() or not self.mode.strip():
            raise ValidationError("image format and mode must not be empty")
        if self.orientation is not None and not 1 <= self.orientation <= 8:
            raise ValidationError("EXIF orientation must be between 1 and 8")
        object.__setattr__(self, "format", self.format.strip().lower())
        object.__setattr__(self, "mode", self.mode.strip())
        object.__setattr__(self, "metadata_keys", tuple(sorted(set(self.metadata_keys))))


@dataclass(frozen=True, slots=True)
class CropBox:
    left: int
    top: int
    right: int
    bottom: int

    def __post_init__(self) -> None:
        if min(self.left, self.top) < 0 or self.right <= self.left or self.bottom <= self.top:
            raise ValidationError("image crop box is invalid")
