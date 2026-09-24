from __future__ import annotations

import pytest

from diva.application.ports.documents import DocumentTransform, DocumentTransformKind
from diva.core.documents import DocumentInfo, PageSelection
from diva.core.errors import ValidationError


def test_document_info_and_page_selection_normalize_values() -> None:
    info = DocumentInfo(" PDF ", 3, False, "  Report  ")
    selection = PageSelection((3, 1, 2))
    assert info == DocumentInfo("pdf", 3, False, "Report")
    assert selection.pages == (3, 1, 2)


@pytest.mark.parametrize(
    "factory",
    [
        lambda: DocumentInfo("", 1, False),
        lambda: DocumentInfo("pdf", 0, False),
        lambda: PageSelection(()),
        lambda: PageSelection((1, 0)),
    ],
)
def test_document_values_reject_invalid_input(factory) -> None:
    with pytest.raises(ValidationError):
        factory()


def test_document_transform_validates_visual_signature() -> None:
    assert (
        DocumentTransform(DocumentTransformKind.SIGN_PDF, signature="  Approved  ").signature
        == "Approved"
    )
    with pytest.raises(ValidationError, match="empty"):
        DocumentTransform(DocumentTransformKind.SIGN_PDF, signature=" ")
    with pytest.raises(ValidationError, match="too long"):
        DocumentTransform(DocumentTransformKind.SIGN_PDF, signature="x" * 201)
