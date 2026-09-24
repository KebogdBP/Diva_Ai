from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diva.application.ports.images import ImageTransform, ImageTransformKind
from diva.core.errors import ValidationError
from diva.core.images import CropBox, ImageFormat, ImageInfo


def test_image_format_exposes_delivery_values() -> None:
    assert ImageFormat.JPEG.extension == "jpg"
    assert ImageFormat.PNG.extension == "png"
    assert ImageFormat.WEBP.mime_type == "image/webp"


@given(
    left=st.integers(min_value=0, max_value=100),
    top=st.integers(min_value=0, max_value=100),
    width=st.integers(min_value=1, max_value=100),
    height=st.integers(min_value=1, max_value=100),
)
def test_crop_box_accepts_every_positive_rectangle(
    left: int,
    top: int,
    width: int,
    height: int,
) -> None:
    box = CropBox(left, top, left + width, top + height)
    assert box.right - box.left == width
    assert box.bottom - box.top == height


@pytest.mark.parametrize("values", [(-1, 0, 1, 1), (0, 0, 0, 1), (0, 2, 1, 1)])
def test_crop_box_rejects_invalid_rectangles(values: tuple[int, int, int, int]) -> None:
    with pytest.raises(ValidationError):
        CropBox(*values)


def test_image_info_normalizes_metadata() -> None:
    info = ImageInfo(10, 20, " PNG ", "RGBA", 1, True, 8, True, ("z", "a", "a"))
    assert info.format == "png"
    assert info.metadata_keys == ("a", "z")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"width": 0},
        {"frames": 0},
        {"format": " "},
        {"orientation": 9},
    ],
)
def test_image_info_rejects_invalid_metadata(kwargs: dict[str, object]) -> None:
    values = {
        "width": 10,
        "height": 10,
        "format": "png",
        "mode": "RGB",
        "frames": 1,
        "has_alpha": False,
        "orientation": None,
        "has_color_profile": False,
        "metadata_keys": (),
        **kwargs,
    }
    with pytest.raises(ValidationError):
        ImageInfo(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_width": 0},
        {"max_height": 0},
        {"quality": 0},
        {"quality": 96},
        {"rotation_degrees": 45},
    ],
)
def test_image_transform_rejects_invalid_bounds(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ImageTransform(ImageTransformKind.RESIZE, **kwargs)  # type: ignore[arg-type]
