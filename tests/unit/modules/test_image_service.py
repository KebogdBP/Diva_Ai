from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from diva.application.ports.images import ImageTransformKind
from diva.core.artifacts import Artifact, ArtifactKind, ArtifactRole
from diva.core.errors import LimitExceededError, UnsupportedInputError, ValidationError
from diva.core.identifiers import ArtifactId, OperationId, UserId
from diva.core.images import CropBox, ImageFormat, ImageInfo
from diva.modules.images.manifest import image_capabilities
from diva.modules.images.service import (
    ImageCompressCommand,
    ImageConvertCommand,
    ImageCropCommand,
    ImageResizeCommand,
    ImageRotateCommand,
    ImageService,
)


class Processor:
    def __init__(self, info: ImageInfo | None = None) -> None:
        self.info = info or ImageInfo(800, 600, "png", "RGBA", 1, True, None, False, ())
        self.requests = []

    async def inspect(self, artifact):
        return self.info

    def transform(self, artifact, request):
        self.requests.append(request)
        return object()


def artifact(kind: ArtifactKind = ArtifactKind.IMAGE) -> Artifact:
    now = datetime(2026, 9, 24, tzinfo=UTC)
    return Artifact(
        ArtifactId(UUID("20000000-0000-4000-8000-000000000001")),
        OperationId(UUID("10000000-0000-4000-8000-000000000001")),
        UserId(42),
        kind,
        ArtifactRole.INPUT,
        "workspaces/42/operation/artifacts/input",
        "image.png",
        "image/png",
        100,
        "a" * 64,
        now,
        now + timedelta(hours=1),
        {},
    )


def test_image_service_maps_all_transform_commands() -> None:
    processor = Processor()
    service = ImageService(processor)
    image = artifact()
    asyncio.run(service.resize(ImageResizeCommand(image, 400, 300)))
    asyncio.run(service.compress(ImageCompressCommand(image, 70)))
    asyncio.run(service.convert(ImageConvertCommand(image, ImageFormat.WEBP, 80)))
    asyncio.run(service.crop(ImageCropCommand(image, CropBox(10, 20, 300, 400))))
    asyncio.run(service.rotate(ImageRotateCommand(image, 90)))
    asyncio.run(service.strip_metadata(image))

    assert [request.kind for request in processor.requests] == list(ImageTransformKind)
    assert processor.requests[0].max_width == 400
    assert processor.requests[1].quality == 70
    assert processor.requests[2].target_format is ImageFormat.WEBP
    assert processor.requests[3].crop_box == CropBox(10, 20, 300, 400)
    assert processor.requests[4].rotation_degrees == 90


def test_inspect_report_is_deterministic() -> None:
    service = ImageService(Processor())
    source = asyncio.run(service.inspect_report(artifact()))

    async def read() -> bytes:
        async with source.open() as incoming:
            return b"".join([chunk async for chunk in incoming.chunks])

    report = asyncio.run(read()).decode()
    assert "Dimensions: 800x600" in report
    assert "Alpha: True" in report
    assert "Metadata: none" in report


def test_image_service_enforces_kind_dimensions_pixels_and_crop() -> None:
    with pytest.raises(UnsupportedInputError):
        asyncio.run(ImageService(Processor()).inspect(artifact(ArtifactKind.AUDIO)))
    with pytest.raises(LimitExceededError, match="dimensions"):
        oversized = ImageInfo(20_000, 1, "png", "RGB", 1, False, None, False, ())
        asyncio.run(ImageService(Processor(oversized)).inspect(artifact()))
    with pytest.raises(LimitExceededError, match="pixel"):
        asyncio.run(
            ImageService(Processor(), max_pixels=100).resize(ImageResizeCommand(artifact(), 20, 20))
        )
    with pytest.raises(ValidationError, match="crop"):
        asyncio.run(
            ImageService(Processor()).crop(ImageCropCommand(artifact(), CropBox(0, 0, 900, 600)))
        )


def test_image_service_rejects_unsupported_source_format_and_invalid_limits() -> None:
    service = ImageService(Processor(ImageInfo(10, 10, "gif", "P", 1, False, None, False, ())))
    with pytest.raises(UnsupportedInputError):
        asyncio.run(service.compress(ImageCompressCommand(artifact())))
    with pytest.raises(ValidationError):
        ImageService(Processor(), max_pixels=0)


def test_image_manifest_is_independent_and_uses_documents_resource_pool() -> None:
    capabilities = image_capabilities(enabled=False)

    assert {item.id for item in capabilities} == {
        "image.inspect",
        "image.resize",
        "image.compress",
        "image.convert",
        "image.crop",
        "image.rotate",
        "image.strip_metadata",
    }
    assert all(item.queue == "documents_cpu" and not item.enabled for item in capabilities)
