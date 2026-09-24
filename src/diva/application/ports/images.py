"""Port for bounded image inspection and transformation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from diva.application.ports.files import ContentSource
from diva.core.artifacts import Artifact
from diva.core.errors import ValidationError
from diva.core.images import CropBox, ImageFormat, ImageInfo


class ImageTransformKind(StrEnum):
    RESIZE = "resize"
    COMPRESS = "compress"
    CONVERT = "convert"
    CROP = "crop"
    ROTATE = "rotate"
    STRIP_METADATA = "strip_metadata"


@dataclass(frozen=True, slots=True)
class ImageTransform:
    kind: ImageTransformKind
    target_format: ImageFormat | None = None
    max_width: int | None = None
    max_height: int | None = None
    quality: int = 85
    crop_box: CropBox | None = None
    rotation_degrees: int = 0

    def __post_init__(self) -> None:
        if self.max_width is not None and self.max_width <= 0:
            raise ValidationError("image maximum width must be positive")
        if self.max_height is not None and self.max_height <= 0:
            raise ValidationError("image maximum height must be positive")
        if not 1 <= self.quality <= 95:
            raise ValidationError("image quality must be between 1 and 95")
        if self.rotation_degrees not in {0, 90, 180, 270}:
            raise ValidationError("image rotation must be 0, 90, 180 or 270 degrees")


class ImageProcessor(Protocol):
    async def inspect(self, artifact: Artifact) -> ImageInfo: ...

    def transform(self, artifact: Artifact, request: ImageTransform) -> ContentSource: ...
