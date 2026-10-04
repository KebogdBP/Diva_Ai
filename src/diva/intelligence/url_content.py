"""Provider-neutral contracts for text available next to a media URL."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from diva.intelligence.contracts import TranscriptChunk


@dataclass(frozen=True, slots=True)
class PlatformSubtitle:
    chunk: TranscriptChunk
    content: bytes
    filename: str
    source_id: str


@dataclass(frozen=True, slots=True)
class PlatformComments:
    content: bytes
    filename: str = "comments.txt"


class CommentTranslator(Protocol):
    async def translate(self, comments: PlatformComments) -> PlatformComments: ...


class PlatformContentProvider(Protocol):
    async def find_subtitles(
        self,
        url: str,
        *,
        preferred_languages: tuple[str, ...] = (),
    ) -> PlatformSubtitle | None: ...

    async def fetch_comments(self, url: str) -> PlatformComments: ...
