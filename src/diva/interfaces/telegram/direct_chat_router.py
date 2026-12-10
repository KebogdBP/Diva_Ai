# ruff: noqa: RUF001
"""Friendly direct AI conversation for private chats and addressed group messages."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import ForceReply, Message

from diva.core.errors import LimitExceededError, ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.intelligence.chat import ChatMessage, ChatRole, DirectChatService
from diva.interfaces.telegram.common_router import MENU_CHAT
from diva.interfaces.telegram.conversation_sessions import (
    AIConversationSessions,
    ConversationKind,
)
from diva.interfaces.telegram.middleware import (
    CorrelationMiddleware,
    ErrorBoundaryMiddleware,
    UserContextMiddleware,
)
from diva.interfaces.telegram.presenters import RussianPresenter

_GENERAL_SUBJECT = UUID(int=0)
_URL = re.compile(r"https?://", re.IGNORECASE)
_MENTION = re.compile(r"^@([A-Za-z0-9_]{5,32})(?:\s+|$)")
_TELEGRAM_CHUNK = 3_900


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


class PendingTextInput(Protocol):
    """Stateful flow that must receive the user's next text before general AI chat."""

    def get(self, user_id: UserId, chat_id: ChatId) -> object | None: ...


def _has_pending_text_input(
    pending_inputs: Sequence[PendingTextInput],
    user_id: UserId,
    chat_id: ChatId,
) -> bool:
    return any(item.get(user_id, chat_id) is not None for item in pending_inputs)


@dataclass(frozen=True, slots=True)
class _History:
    messages: tuple[ChatMessage, ...]
    expires_at: float


class DirectChatSessions:
    """Keep short-lived turn history while the shared conversation mode is GENERAL."""

    def __init__(
        self,
        modes: AIConversationSessions,
        *,
        ttl_seconds: float = 30 * 60,
        max_sessions: int = 1_000,
        max_messages: int = 20,
        max_characters: int = 16_000,
        max_active_requests: int = 4,
        monotonic: MonotonicClock = time.monotonic,
    ) -> None:
        if (
            min(
                ttl_seconds,
                max_sessions,
                max_messages,
                max_characters,
                max_active_requests,
            )
            <= 0
        ):
            raise ValueError("direct chat session limits must be positive")
        self._modes = modes
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._max_messages = max_messages
        self._max_characters = max_characters
        self._max_active_requests = max_active_requests
        self._monotonic = monotonic
        self._items: dict[tuple[int, int], _History] = {}
        self._active_requests: set[tuple[int, int]] = set()

    def active(self, user_id: UserId, chat_id: ChatId) -> bool:
        self._purge_expired()
        active = self._modes.get(user_id, chat_id, ConversationKind.GENERAL) is not None
        if not active:
            self._items.pop((user_id.value, chat_id.value), None)
        return active

    def begin(self, user_id: UserId, chat_id: ChatId) -> None:
        self._purge_expired()
        self._make_room()
        self._modes.begin(
            user_id,
            chat_id,
            ConversationKind.GENERAL,
            _GENERAL_SUBJECT,
        )
        self._items[(user_id.value, chat_id.value)] = _History(
            (), self._monotonic() + self._ttl_seconds
        )

    def ensure(self, user_id: UserId, chat_id: ChatId) -> None:
        if not self.active(user_id, chat_id):
            self.begin(user_id, chat_id)

    def history(self, user_id: UserId, chat_id: ChatId) -> tuple[ChatMessage, ...]:
        if not self.active(user_id, chat_id):
            return ()
        item = self._items.get((user_id.value, chat_id.value))
        return () if item is None else item.messages

    def mode(self, user_id: UserId, chat_id: ChatId) -> ConversationKind | None:
        current = self._modes.current(user_id, chat_id)
        return None if current is None else current.kind

    def record(
        self,
        user_id: UserId,
        chat_id: ChatId,
        prompt: str,
        answer: str,
    ) -> None:
        self.ensure(user_id, chat_id)
        key = (user_id.value, chat_id.value)
        previous = self._items.get(key)
        messages = list(previous.messages if previous is not None else ())
        messages.extend(
            (ChatMessage(ChatRole.USER, prompt), ChatMessage(ChatRole.ASSISTANT, answer))
        )
        if len(messages) > self._max_messages:
            messages = messages[-self._max_messages :]
        while len(messages) > 2 and sum(len(item.text) for item in messages) > self._max_characters:
            del messages[:2]
        self._items[key] = _History(tuple(messages), self._monotonic() + self._ttl_seconds)
        self._modes.refresh(user_id, chat_id)

    def clear(self, user_id: UserId, chat_id: ChatId) -> None:
        current = self._modes.current(user_id, chat_id)
        if current is not None and current.kind is ConversationKind.GENERAL:
            self._modes.clear(user_id, chat_id)
        self._items.pop((user_id.value, chat_id.value), None)

    def begin_request(self, user_id: UserId, chat_id: ChatId) -> None:
        key = (user_id.value, chat_id.value)
        if key in self._active_requests:
            raise LimitExceededError("a direct chat request is already active")
        if len(self._active_requests) >= self._max_active_requests:
            raise LimitExceededError("direct chat is temporarily at capacity")
        self._active_requests.add(key)

    def end_request(self, user_id: UserId, chat_id: ChatId) -> None:
        self._active_requests.discard((user_id.value, chat_id.value))

    def _make_room(self) -> None:
        if len(self._items) < self._max_sessions:
            return
        oldest = min(self._items, key=lambda key: self._items[key].expires_at)
        self._items.pop(oldest)

    def _purge_expired(self) -> None:
        now = self._monotonic()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            self._items.pop(key)


class DirectChatTextFilter(BaseFilter):
    def __init__(
        self,
        sessions: DirectChatSessions,
        pending_inputs: Sequence[PendingTextInput] = (),
    ) -> None:
        self._sessions = sessions
        self._pending_inputs = tuple(pending_inputs)

    async def __call__(self, message: Message, user_id: UserId, chat_id: ChatId) -> bool:
        text = (message.text or "").strip()
        if not text or text.startswith("/") or _URL.search(text):
            return False
        if _has_pending_text_input(self._pending_inputs, user_id, chat_id):
            return False
        current = self._sessions.mode(user_id, chat_id)
        if current is not None and current is not ConversationKind.GENERAL:
            return False
        return message.chat.type == "private" or self._sessions.active(user_id, chat_id)


class BotMentionFilter(BaseFilter):
    def __init__(self) -> None:
        self._username: str | None = None

    async def __call__(self, message: Message, bot: Bot) -> bool:
        match = _MENTION.match((message.text or "").strip())
        if match is None:
            return False
        return match.group(1).casefold() == (await self.username(bot)).casefold()

    async def username(self, bot: Bot) -> str:
        if self._username is None:
            me = await bot.get_me()
            if not me.username:
                raise ValidationError("Telegram bot username is not configured")
            self._username = me.username
        return self._username


class GroupReplyToDivaFilter(BaseFilter):
    """Accept a reply to Diva without requiring a command or username."""

    def __init__(
        self,
        sessions: DirectChatSessions,
        pending_inputs: Sequence[PendingTextInput] = (),
    ) -> None:
        self._sessions = sessions
        self._pending_inputs = tuple(pending_inputs)

    async def __call__(
        self,
        message: Message,
        bot: Bot,
        user_id: UserId,
        chat_id: ChatId,
    ) -> bool:
        text = (message.text or "").strip()
        if not text or text.startswith("/") or _URL.search(text) or message.chat.type == "private":
            return False
        if _has_pending_text_input(self._pending_inputs, user_id, chat_id):
            return False
        current = self._sessions.mode(user_id, chat_id)
        if current is not None and current is not ConversationKind.GENERAL:
            return False
        replied = message.reply_to_message
        return (
            replied is not None
            and replied.from_user is not None
            and replied.from_user.is_bot
            and replied.from_user.id == bot.id
        )


def _force_reply() -> ForceReply:
    return ForceReply(
        selective=True,
        input_field_placeholder="Ответьте Diva…",
    )


async def handle_chat_prompt(
    message: Message,
    chat: DirectChatService,
    sessions: DirectChatSessions,
    user_id: UserId,
    chat_id: ChatId,
    prompt: str,
) -> None:
    normalized = prompt.strip()
    if not normalized:
        raise ValidationError("Вопрос не может быть пустым")
    sessions.ensure(user_id, chat_id)
    sessions.begin_request(user_id, chat_id)
    try:
        if message.bot is not None:
            await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
        response = await chat.answer(sessions.history(user_id, chat_id), normalized)
    finally:
        sessions.end_request(user_id, chat_id)
    sessions.record(user_id, chat_id, normalized, response.text)
    chunks = _split_message(response.text)
    for chunk in chunks[:-1]:
        await message.answer(chunk)
    await message.answer(chunks[-1], reply_markup=_force_reply())


async def handle_chat_command(
    message: Message,
    chat: DirectChatService,
    sessions: DirectChatSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2 and parts[1].strip():
        await handle_chat_prompt(message, chat, sessions, user_id, chat_id, parts[1])
        return
    sessions.ensure(user_id, chat_id)
    await message.answer(
        "💜 Я здесь! Напишите мне вопрос обычным сообщением — я помню наш разговор "
        "30 минут.\n\nВ группе просто ответьте на это сообщение. Для чистого контекста "
        "используйте /newchat, а завершить разговор можно командой /endchat ✨",
        reply_markup=_force_reply(),
    )


async def handle_new_chat(
    message: Message,
    sessions: DirectChatSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    sessions.begin(user_id, chat_id)
    await message.answer(
        "🧹 Готово — предыдущий контекст очищен. О чём поговорим? 💜",
        reply_markup=_force_reply(),
    )


async def handle_end_chat(
    message: Message,
    sessions: DirectChatSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    sessions.clear(user_id, chat_id)
    await message.answer(
        "✅ Я завершила наш разговор. Позовите меня командой /diva, когда понадоблюсь 💜"
    )


async def handle_mention(
    message: Message,
    bot: Bot,
    mention_filter: BotMentionFilter,
    chat: DirectChatService,
    sessions: DirectChatSessions,
    user_id: UserId,
    chat_id: ChatId,
) -> None:
    username = await mention_filter.username(bot)
    prompt = re.sub(rf"^@{re.escape(username)}(?:\s+|$)", "", message.text or "", flags=re.I)
    if prompt.strip():
        await handle_chat_prompt(message, chat, sessions, user_id, chat_id, prompt)
        return
    await handle_chat_command(message, chat, sessions, user_id, chat_id)


def build_direct_chat_router(
    chat: DirectChatService,
    presenter: RussianPresenter,
    modes: AIConversationSessions,
    *,
    pending_inputs: Sequence[PendingTextInput] = (),
) -> Router:
    router = Router(name="direct_chat")
    sessions = DirectChatSessions(modes)
    mention_filter = BotMentionFilter()

    async def command(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_chat_command(message, chat, sessions, user_id, chat_id)

    async def new_chat(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_new_chat(message, sessions, user_id, chat_id)

    async def end_chat(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_end_chat(message, sessions, user_id, chat_id)

    async def mention(
        message: Message,
        bot: Bot,
        user_id: UserId,
        chat_id: ChatId,
    ) -> None:
        await handle_mention(message, bot, mention_filter, chat, sessions, user_id, chat_id)

    async def text(message: Message, user_id: UserId, chat_id: ChatId) -> None:
        await handle_chat_prompt(
            message,
            chat,
            sessions,
            user_id,
            chat_id,
            message.text or "",
        )

    router.message.register(command, Command("diva", "chat"))
    router.message.register(new_chat, Command("newchat"))
    router.message.register(end_chat, Command("endchat"))
    router.message.register(command, F.text == MENU_CHAT)
    router.message.register(mention, F.text, mention_filter)
    router.message.register(text, F.text, GroupReplyToDivaFilter(sessions, pending_inputs))
    router.message.register(text, F.text, DirectChatTextFilter(sessions, pending_inputs))
    router.message.outer_middleware(ErrorBoundaryMiddleware(presenter))
    router.message.outer_middleware(CorrelationMiddleware())
    router.message.outer_middleware(UserContextMiddleware())
    return router


def _split_message(text: str) -> tuple[str, ...]:
    remaining = text.strip()
    chunks: list[str] = []
    while len(remaining) > _TELEGRAM_CHUNK:
        split_at = remaining.rfind("\n", 0, _TELEGRAM_CHUNK)
        if split_at < _TELEGRAM_CHUNK // 2:
            split_at = remaining.rfind(" ", 0, _TELEGRAM_CHUNK)
        if split_at <= 0:
            split_at = _TELEGRAM_CHUNK
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return tuple(chunks)
