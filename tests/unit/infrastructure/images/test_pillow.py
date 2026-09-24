from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from PIL import Image, PngImagePlugin

from diva.application.ports.images import ImageTransform, ImageTransformKind
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import LimitExceededError, UnsupportedInputError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.images import CropBox, ImageFormat
from diva.infrastructure.images.pillow import PillowImageProcessor

FIXTURES = Path(__file__).parents[3] / "fixtures" / "images"


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path

    @asynccontextmanager
    async def local_path(self, artifact):
        yield self.path


def artifact(path: Path, mime_type: str = "image/png") -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
        OperationId(UUID("10000000-0000-4000-8000-000000000001")),
        UserId(42),
        ArtifactKind.IMAGE,
        ArtifactRole.INPUT,
        "workspaces/42/operation/artifacts/input",
        path.name,
        mime_type,
        path.stat().st_size,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


async def render(processor, item, request) -> bytes:
    source = processor.transform(item, request)
    async with source.open() as incoming:
        return b"".join([chunk async for chunk in incoming.chunks])


def test_inspect_applies_exif_orientation_without_mutating_source(tmp_path: Path) -> None:
    path = tmp_path / "oriented.jpg"
    image = Image.new("RGB", (8, 4), "red")
    exif = Image.Exif()
    exif[274] = 6
    image.save(path, exif=exif)
    processor = PillowImageProcessor(Store(path))  # type: ignore[arg-type]

    info = asyncio.run(processor.inspect(artifact(path, "image/jpeg")))

    assert (info.width, info.height) == (4, 8)
    assert info.orientation == 6
    assert path.is_file()


def test_golden_transparent_fixture_has_stable_pixels(tmp_path: Path) -> None:
    path = tmp_path / "golden.png"
    path.write_bytes(base64.b64decode((FIXTURES / "golden-rgba.png.b64").read_text().strip()))
    processor = PillowImageProcessor(Store(path))  # type: ignore[arg-type]

    info = asyncio.run(processor.inspect(artifact(path)))
    output_bytes = asyncio.run(
        render(
            processor,
            artifact(path),
            ImageTransform(ImageTransformKind.STRIP_METADATA, ImageFormat.PNG),
        )
    )

    assert (info.width, info.height, info.has_alpha) == (2, 1, True)
    with Image.open(BytesIO(output_bytes)) as output:
        assert list(output.get_flattened_data()) == [(255, 0, 0, 255), (0, 0, 255, 0)]


def test_resize_crop_rotate_and_convert_preserve_expected_geometry_and_alpha(
    tmp_path: Path,
) -> None:
    path = tmp_path / "transparent.png"
    Image.new("RGBA", (20, 10), (255, 0, 0, 100)).save(path)
    item = artifact(path)
    processor = PillowImageProcessor(Store(path))  # type: ignore[arg-type]

    resized = asyncio.run(
        render(
            processor,
            item,
            ImageTransform(
                ImageTransformKind.RESIZE,
                ImageFormat.PNG,
                max_width=5,
                max_height=5,
            ),
        )
    )
    cropped = asyncio.run(
        render(
            processor,
            item,
            ImageTransform(
                ImageTransformKind.CROP,
                ImageFormat.PNG,
                crop_box=CropBox(0, 0, 6, 8),
            ),
        )
    )
    rotated = asyncio.run(
        render(
            processor,
            item,
            ImageTransform(
                ImageTransformKind.ROTATE,
                ImageFormat.PNG,
                rotation_degrees=90,
            ),
        )
    )
    jpeg = asyncio.run(
        render(
            processor,
            item,
            ImageTransform(ImageTransformKind.CONVERT, ImageFormat.JPEG),
        )
    )

    with Image.open(BytesIO(resized)) as output:
        assert output.size == (5, 3) and "A" in output.getbands()
    with Image.open(BytesIO(cropped)) as output:
        assert output.size == (6, 8)
    with Image.open(BytesIO(rotated)) as output:
        assert output.size == (10, 20)
    with Image.open(BytesIO(jpeg)) as output:
        assert output.mode == "RGB" and output.format == "JPEG"


def test_strip_metadata_removes_text_and_profile(tmp_path: Path) -> None:
    path = tmp_path / "metadata.png"
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("private", "secret")
    Image.new("RGB", (5, 5), "blue").save(path, pnginfo=metadata)
    item = artifact(path)
    processor = PillowImageProcessor(Store(path))  # type: ignore[arg-type]

    output_bytes = asyncio.run(
        render(
            processor,
            item,
            ImageTransform(ImageTransformKind.STRIP_METADATA, ImageFormat.PNG),
        )
    )

    with Image.open(BytesIO(output_bytes)) as output:
        assert "private" not in output.info
        assert "exif" not in output.info
        assert "icc_profile" not in output.info


def test_animated_images_are_explicitly_inspect_only(tmp_path: Path) -> None:
    path = tmp_path / "animated.gif"
    frames = [Image.new("RGB", (4, 4), color) for color in ("red", "blue")]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=10, loop=0)
    item = artifact(path, "image/gif")
    processor = PillowImageProcessor(Store(path))  # type: ignore[arg-type]

    info = asyncio.run(processor.inspect(item))
    assert info.frames == 2
    with pytest.raises(UnsupportedInputError, match="inspect-only"):
        asyncio.run(
            render(
                processor,
                item,
                ImageTransform(ImageTransformKind.CONVERT, ImageFormat.PNG),
            )
        )


def test_pillow_adapter_bounds_decompression_and_output(tmp_path: Path) -> None:
    path = tmp_path / "large.png"
    Image.new("RGB", (20, 20), "red").save(path)
    item = artifact(path)
    with pytest.raises(LimitExceededError, match="pixel"):
        asyncio.run(PillowImageProcessor(Store(path), max_pixels=100).inspect(item))  # type: ignore[arg-type]
    with pytest.raises(LimitExceededError, match="byte"):
        asyncio.run(
            render(
                PillowImageProcessor(Store(path), max_output_bytes=1),  # type: ignore[arg-type]
                item,
                ImageTransform(ImageTransformKind.COMPRESS, ImageFormat.PNG),
            )
        )
