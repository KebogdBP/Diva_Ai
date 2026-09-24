"""Bounded Pillow adapter with explicit metadata, animation and alpha behavior."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from diva.application.ports.files import ArtifactStore, IncomingContent
from diva.application.ports.images import ImageTransform, ImageTransformKind
from diva.core.artifacts import Artifact
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.core.images import ImageFormat, ImageInfo

_EXIF_ORIENTATION = 274


class PillowImageProcessor:
    def __init__(
        self,
        store: ArtifactStore,
        *,
        max_pixels: int = 40_000_000,
        max_output_bytes: int = 100 * 1024 * 1024,
        chunk_size: int = 64 * 1024,
    ) -> None:
        if min(max_pixels, max_output_bytes, chunk_size) <= 0:
            raise ValueError("Pillow image limits must be positive")
        self._store = store
        self._max_pixels = max_pixels
        self._max_output_bytes = max_output_bytes
        self._chunk_size = chunk_size

    async def inspect(self, artifact: Artifact) -> ImageInfo:
        async with self._store.local_path(artifact) as path:
            return await asyncio.to_thread(self._inspect_path, path)

    def transform(self, artifact: Artifact, request: ImageTransform) -> _PillowContentSource:
        return _PillowContentSource(self, artifact, request)

    def _inspect_path(self, path: Path) -> ImageInfo:
        try:
            with Image.open(path) as image:
                self._require_safe_dimensions(image)
                orientation = image.getexif().get(_EXIF_ORIENTATION)
                oriented_size = ImageOps.exif_transpose(image).size
                return ImageInfo(
                    oriented_size[0],
                    oriented_size[1],
                    (image.format or "unknown").lower(),
                    image.mode,
                    getattr(image, "n_frames", 1),
                    "A" in image.getbands() or "transparency" in image.info,
                    orientation if isinstance(orientation, int) else None,
                    "icc_profile" in image.info,
                    tuple(str(key) for key in image.info),
                )
        except (OSError, UnidentifiedImageError) as error:
            raise UnsupportedInputError("Pillow could not inspect image") from error

    def _render(self, source: Path, output: Path, request: ImageTransform) -> None:
        try:
            with Image.open(source) as opened:
                self._require_safe_dimensions(opened)
                if getattr(opened, "n_frames", 1) != 1:
                    raise UnsupportedInputError("animated images are inspect-only")
                image = ImageOps.exif_transpose(opened)
                image.load()
                image = self._apply(image, request)
                target = request.target_format or _image_format(opened.format)
                save_image, options = _prepare_output(image, target, request, opened.info)
                save_image.save(output, format=target.value.upper(), **options)
        except (OSError, UnidentifiedImageError, ValueError) as error:
            raise UnsupportedInputError("Pillow could not process image") from error
        size = output.stat().st_size if output.is_file() else 0
        if size <= 0:
            raise UnsupportedInputError("Pillow produced an empty output")
        if size > self._max_output_bytes:
            raise LimitExceededError("image output exceeds configured byte limit")

    def _apply(self, image: Image.Image, request: ImageTransform) -> Image.Image:
        if request.kind is ImageTransformKind.RESIZE:
            if request.max_width is None or request.max_height is None:
                raise UnsupportedInputError("resize dimensions are missing")
            result = image.copy()
            result.thumbnail((request.max_width, request.max_height), Image.Resampling.LANCZOS)
            return result
        if request.kind is ImageTransformKind.CROP:
            if request.crop_box is None:
                raise UnsupportedInputError("crop box is missing")
            box = request.crop_box
            return image.crop((box.left, box.top, box.right, box.bottom))
        if request.kind is ImageTransformKind.ROTATE:
            return image.rotate(-request.rotation_degrees, expand=True)
        return image.copy()

    def _require_safe_dimensions(self, image: Image.Image) -> None:
        if image.width * image.height > self._max_pixels:
            raise LimitExceededError("image decompression exceeds pixel limit")


class _PillowContentSource:
    def __init__(
        self,
        processor: PillowImageProcessor,
        artifact: Artifact,
        request: ImageTransform,
    ) -> None:
        self._processor = processor
        self._artifact = artifact
        self._request = request

    def open(self) -> AbstractAsyncContextManager[IncomingContent]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[IncomingContent]:
        target = self._request.target_format or ImageFormat.PNG
        with tempfile.TemporaryDirectory(prefix="diva-image-") as directory:
            output = Path(directory) / f"image.{target.extension}"
            async with self._processor._store.local_path(self._artifact) as source:
                await asyncio.to_thread(self._processor._render, source, output, self._request)
            yield IncomingContent(
                output.name,
                target.mime_type,
                output.stat().st_size,
                _file_chunks(output, self._processor._chunk_size),
            )


def _prepare_output(
    image: Image.Image,
    target: ImageFormat,
    request: ImageTransform,
    source_info: Mapping[str | tuple[int, int], object],
) -> tuple[Image.Image, dict[str, object]]:
    output = image
    options: dict[str, object] = {}
    if target is ImageFormat.JPEG:
        if "A" in output.getbands():
            background = Image.new("RGB", output.size, "white")
            background.paste(output, mask=output.getchannel("A"))
            output = background
        elif output.mode not in {"RGB", "L", "CMYK"}:
            output = output.convert("RGB")
        options.update(quality=request.quality, optimize=True)
    elif target is ImageFormat.WEBP:
        options.update(quality=request.quality, method=6)
    elif request.kind is ImageTransformKind.COMPRESS:
        options["optimize"] = True
    if request.kind is not ImageTransformKind.STRIP_METADATA:
        profile = source_info.get("icc_profile")
        if isinstance(profile, bytes):
            options["icc_profile"] = profile
    return output, options


def _image_format(value: str | None) -> ImageFormat:
    normalized = "jpeg" if value == "JPEG" else (value or "").lower()
    try:
        return ImageFormat(normalized)
    except ValueError as error:
        raise UnsupportedInputError("image source format is not supported") from error


async def _file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)
