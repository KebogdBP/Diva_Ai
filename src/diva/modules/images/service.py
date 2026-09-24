"""Typed image use cases independent from Documents and Pillow."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

from diva.application.ports.files import ContentSource, IncomingContent
from diva.application.ports.images import ImageProcessor, ImageTransform, ImageTransformKind
from diva.core.artifacts import Artifact, ArtifactKind
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.images import CropBox, ImageFormat, ImageInfo


@dataclass(frozen=True, slots=True)
class ImageResizeCommand:
    artifact: Artifact
    max_width: int
    max_height: int


@dataclass(frozen=True, slots=True)
class ImageCompressCommand:
    artifact: Artifact
    quality: int = 75


@dataclass(frozen=True, slots=True)
class ImageConvertCommand:
    artifact: Artifact
    target_format: ImageFormat
    quality: int = 85


@dataclass(frozen=True, slots=True)
class ImageCropCommand:
    artifact: Artifact
    box: CropBox


@dataclass(frozen=True, slots=True)
class ImageRotateCommand:
    artifact: Artifact
    degrees: int


class ImageService:
    def __init__(
        self,
        processor: ImageProcessor,
        *,
        max_pixels: int = 40_000_000,
        max_dimension: int = 12_000,
    ) -> None:
        if max_pixels <= 0 or max_dimension <= 0:
            raise ValidationError("image limits must be positive")
        self._processor = processor
        self._max_pixels = max_pixels
        self._max_dimension = max_dimension

    async def inspect(self, artifact: Artifact) -> ImageInfo:
        _require_image(artifact)
        info = await self._processor.inspect(artifact)
        self._validate_info(info)
        return info

    async def inspect_report(self, artifact: Artifact) -> ContentSource:
        info = await self.inspect(artifact)
        orientation = "none" if info.orientation is None else str(info.orientation)
        content = (
            f"Format: {info.format}\nDimensions: {info.width}x{info.height}\n"
            f"Mode: {info.mode}\nFrames: {info.frames}\nAlpha: {info.has_alpha}\n"
            f"EXIF orientation: {orientation}\nColor profile: {info.has_color_profile}\n"
            f"Metadata: {', '.join(info.metadata_keys) or 'none'}\n"
        ).encode()
        return _BytesSource("image-info.txt", "text/plain", content)

    async def resize(self, command: ImageResizeCommand) -> ContentSource:
        info = await self.inspect(command.artifact)
        if min(command.max_width, command.max_height) <= 0:
            raise ValidationError("resize dimensions must be positive")
        if max(command.max_width, command.max_height) > self._max_dimension:
            raise LimitExceededError("resize dimensions exceed configured limit")
        if command.max_width * command.max_height > self._max_pixels:
            raise LimitExceededError("resize pixel count exceeds configured limit")
        return self._processor.transform(
            command.artifact,
            ImageTransform(
                ImageTransformKind.RESIZE,
                target_format=_source_format(info),
                max_width=command.max_width,
                max_height=command.max_height,
            ),
        )

    async def compress(self, command: ImageCompressCommand) -> ContentSource:
        info = await self.inspect(command.artifact)
        target = _source_format(info)
        return self._processor.transform(
            command.artifact,
            ImageTransform(
                ImageTransformKind.COMPRESS,
                target_format=target,
                quality=command.quality,
            ),
        )

    async def convert(self, command: ImageConvertCommand) -> ContentSource:
        await self.inspect(command.artifact)
        return self._processor.transform(
            command.artifact,
            ImageTransform(
                ImageTransformKind.CONVERT,
                target_format=command.target_format,
                quality=command.quality,
            ),
        )

    async def crop(self, command: ImageCropCommand) -> ContentSource:
        info = await self.inspect(command.artifact)
        if command.box.right > info.width or command.box.bottom > info.height:
            raise ValidationError("crop box exceeds oriented image dimensions")
        return self._processor.transform(
            command.artifact,
            ImageTransform(
                ImageTransformKind.CROP,
                target_format=_source_format(info),
                crop_box=command.box,
            ),
        )

    async def rotate(self, command: ImageRotateCommand) -> ContentSource:
        info = await self.inspect(command.artifact)
        return self._processor.transform(
            command.artifact,
            ImageTransform(
                ImageTransformKind.ROTATE,
                target_format=_source_format(info),
                rotation_degrees=command.degrees,
            ),
        )

    async def strip_metadata(self, artifact: Artifact) -> ContentSource:
        info = await self.inspect(artifact)
        return self._processor.transform(
            artifact,
            ImageTransform(ImageTransformKind.STRIP_METADATA, target_format=_source_format(info)),
        )

    def _validate_info(self, info: ImageInfo) -> None:
        if info.width > self._max_dimension or info.height > self._max_dimension:
            raise LimitExceededError("image dimensions exceed configured limit")
        if info.width * info.height > self._max_pixels:
            raise LimitExceededError("image pixel count exceeds configured limit")


def _require_image(artifact: Artifact) -> None:
    if artifact.kind is not ArtifactKind.IMAGE:
        raise UnsupportedInputError("image capability requires an image artifact")


def _source_format(info: ImageInfo) -> ImageFormat:
    try:
        return ImageFormat(info.format)
    except ValueError as error:
        raise UnsupportedInputError("image source format is not supported for output") from error


class _BytesSource:
    def __init__(self, filename: str, mime_type: str, content: bytes) -> None:
        self._filename = filename
        self._mime_type = mime_type
        self._content = content

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        async def chunks() -> AsyncIterator[bytes]:
            yield self._content

        yield IncomingContent(self._filename, self._mime_type, len(self._content), chunks())
