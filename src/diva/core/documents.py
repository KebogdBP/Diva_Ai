"""Document metadata and page-selection values."""

from __future__ import annotations

from dataclasses import dataclass

from diva.core.errors import ValidationError


@dataclass(frozen=True, slots=True)
class DocumentInfo:
    format: str
    page_count: int | None
    encrypted: bool
    title: str | None = None

    def __post_init__(self) -> None:
        normalized = self.format.strip().lower()
        title = None if self.title is None else self.title.strip() or None
        if not normalized:
            raise ValidationError("document format must not be empty")
        if self.page_count is not None and self.page_count <= 0:
            raise ValidationError("document page count must be positive when known")
        object.__setattr__(self, "format", normalized)
        object.__setattr__(self, "title", title)


@dataclass(frozen=True, slots=True)
class PageSelection:
    pages: tuple[int, ...]

    def __post_init__(self) -> None:
        if not self.pages or any(isinstance(page, bool) or page <= 0 for page in self.pages):
            raise ValidationError("PDF page selection must contain positive one-based pages")
        object.__setattr__(self, "pages", tuple(self.pages))
