"""Short-lived AI conversation context shared by Telegram routers."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from diva.core.identifiers import ChatId, UserId


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


class ConversationKind(StrEnum):
    GENERAL = "general"
    COMMENTS = "comments"
    TRANSCRIPT = "transcript"


@dataclass(frozen=True, slots=True)
class ConversationContext:
    kind: ConversationKind
    subject_id: UUID
    expires_at: float


class AIConversationSessions:
    """Keeps one active, bounded AI context per user and chat."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 30 * 60,
        max_sessions: int = 1_000,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_sessions <= 0:
            raise ValueError("AI conversation session limits must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], ConversationContext] = {}

    def begin(
        self,
        user_id: UserId,
        chat_id: ChatId,
        kind: ConversationKind,
        subject_id: UUID,
    ) -> None:
        self._purge_expired()
        if len(self._items) >= self._max_sessions:
            oldest = min(self._items, key=lambda key: self._items[key].expires_at)
            self._items.pop(oldest)
        self._items[(user_id.value, chat_id.value)] = ConversationContext(
            kind,
            subject_id,
            self._monotonic() + self._ttl_seconds,
        )

    def get(
        self,
        user_id: UserId,
        chat_id: ChatId,
        kind: ConversationKind,
    ) -> ConversationContext | None:
        self._purge_expired()
        item = self._items.get((user_id.value, chat_id.value))
        if item is None or item.kind is not kind:
            return None
        return item

    def current(self, user_id: UserId, chat_id: ChatId) -> ConversationContext | None:
        self._purge_expired()
        return self._items.get((user_id.value, chat_id.value))

    def refresh(self, user_id: UserId, chat_id: ChatId) -> None:
        key = (user_id.value, chat_id.value)
        item = self._items.get(key)
        if item is not None:
            self._items[key] = ConversationContext(
                item.kind,
                item.subject_id,
                self._monotonic() + self._ttl_seconds,
            )

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        self._items.pop((user_id.value, chat_id.value), None)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            self._items.pop(key)
