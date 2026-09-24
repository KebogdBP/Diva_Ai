"""Small deterministic lexical index over transcript segments."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from diva.core.errors import ValidationError
from diva.core.transcripts import Transcript, TranscriptSegment
from diva.intelligence.language import require_finite_score

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class RetrievalHit:
    segment: TranscriptSegment
    score: float

    def __post_init__(self) -> None:
        require_finite_score(self.score)


class TranscriptIndex:
    def __init__(self, transcript: Transcript) -> None:
        self._transcript = transcript
        self._tokens = tuple(_tokens(segment.text) for segment in transcript.segments)
        document_count = len(self._tokens)
        frequencies = Counter(token for tokens in self._tokens for token in set(tokens))
        self._idf = {
            token: math.log(1 + (document_count - count + 0.5) / (count + 0.5))
            for token, count in frequencies.items()
        }

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        max_characters: int = 12_000,
    ) -> tuple[RetrievalHit, ...]:
        if isinstance(limit, bool) or limit <= 0:
            raise ValidationError("retrieval limit must be positive")
        if isinstance(max_characters, bool) or max_characters <= 0:
            raise ValidationError("retrieval character budget must be positive")
        query_tokens = Counter(_tokens(query))
        if not query_tokens:
            raise ValidationError("retrieval query must contain searchable text")
        scored: list[RetrievalHit] = []
        for segment, tokens in zip(self._transcript.segments, self._tokens, strict=True):
            term_frequency = Counter(tokens)
            score = sum(
                min(term_frequency[token], query_count) * self._idf.get(token, 0)
                for token, query_count in query_tokens.items()
            )
            if score > 0:
                scored.append(RetrievalHit(segment, score))
        ranked = sorted(
            scored,
            key=lambda item: (-item.score, item.segment.start_ms, item.segment.index),
        )
        selected: list[RetrievalHit] = []
        used = 0
        for hit in ranked:
            required = len(hit.segment.text)
            if selected and used + required > max_characters:
                continue
            if not selected and required > max_characters:
                continue
            selected.append(hit)
            used += required
            if len(selected) == limit:
                break
        return tuple(selected)


def _tokens(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return tuple(_TOKEN.findall(normalized))
