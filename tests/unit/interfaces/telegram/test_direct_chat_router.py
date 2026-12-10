from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from diva.core.errors import LimitExceededError, ValidationError
from diva.core.identifiers import ChatId, UserId
from diva.intelligence.chat import ChatModelResponse
from diva.interfaces.telegram.conversation_sessions import (
    AIConversationSessions,
    ConversationKind,
)
from diva.interfaces.telegram.direct_chat_router import (
    BotMentionFilter,
    DirectChatSessions,
    DirectChatTextFilter,
    GroupReplyToDivaFilter,
    _split_message,
    build_direct_chat_router,
    handle_chat_command,
    handle_chat_prompt,
    handle_end_chat,
    handle_mention,
    handle_new_chat,
)
from diva.interfaces.telegram.presenters import RussianPresenter


class Chat:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[object, ...], str]] = []

    async def answer(self, history, prompt):
        self.calls.append((history, prompt))
        return ChatModelResponse(f"Ответ на: {prompt} 💜", 10, 4)


class PendingInput:
    def __init__(self, *, active: bool) -> None:
        self.active = active

    def get(self, user_id: UserId, chat_id: ChatId) -> object | None:
        del user_id, chat_id
        return object() if self.active else None


def _message(text: str, *, chat_type: str = "private", reply_to_message=None):
    return SimpleNamespace(
        text=text,
        chat=SimpleNamespace(id=100, type=chat_type),
        bot=SimpleNamespace(send_chat_action=AsyncMock()),
        reply_to_message=reply_to_message,
        answer=AsyncMock(),
    )


def test_command_opens_selective_reply_and_follow_up_keeps_context() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    chat = Chat()
    opening = _message("/diva@idivaibot")
    first = _message("Привет")
    second = _message("Как меня зовут?")
    user_id, chat_id = UserId(42), ChatId(100)

    asyncio.run(handle_chat_command(opening, chat, sessions, user_id, chat_id))
    asyncio.run(handle_chat_prompt(first, chat, sessions, user_id, chat_id, first.text))
    asyncio.run(handle_chat_prompt(second, chat, sessions, user_id, chat_id, second.text))

    force_reply = opening.answer.await_args.kwargs["reply_markup"]
    assert force_reply.force_reply is True
    assert force_reply.selective is True
    assert chat.calls[0][0] == ()
    assert [item.text for item in chat.calls[1][0]] == ["Привет", "Ответ на: Привет 💜"]
    assert modes.get(user_id, chat_id, ConversationKind.GENERAL) is not None


def test_inline_command_answers_immediately_and_new_or_end_controls_context() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    chat = Chat()
    user_id, chat_id = UserId(42), ChatId(100)

    asyncio.run(
        handle_chat_command(_message("/diva Расскажи шутку"), chat, sessions, user_id, chat_id)
    )
    assert chat.calls[0][1] == "Расскажи шутку"

    new_message = _message("/newchat")
    asyncio.run(handle_new_chat(new_message, sessions, user_id, chat_id))
    assert sessions.history(user_id, chat_id) == ()

    end_message = _message("/endchat")
    asyncio.run(handle_end_chat(end_message, sessions, user_id, chat_id))
    assert sessions.active(user_id, chat_id) is False


def test_material_mode_preempts_general_chat_and_discards_old_history() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    user_id, chat_id = UserId(42), ChatId(100)
    sessions.begin(user_id, chat_id)
    sessions.record(user_id, chat_id, "one", "two")
    modes.begin(
        user_id,
        chat_id,
        ConversationKind.COMMENTS,
        UUID("00000000-0000-4000-8000-000000000001"),
    )

    assert sessions.active(user_id, chat_id) is False
    assert sessions.history(user_id, chat_id) == ()


def test_private_text_filter_ignores_urls_commands_and_material_context() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    filter_ = DirectChatTextFilter(sessions)
    user_id, chat_id = UserId(42), ChatId(100)

    assert asyncio.run(filter_(_message("Привет"), user_id, chat_id)) is True
    assert asyncio.run(filter_(_message("https://example.com"), user_id, chat_id)) is False
    assert asyncio.run(filter_(_message("/help"), user_id, chat_id)) is False
    modes.begin(
        user_id,
        chat_id,
        ConversationKind.TRANSCRIPT,
        UUID("00000000-0000-4000-8000-000000000001"),
    )
    assert asyncio.run(filter_(_message("Что там?"), user_id, chat_id)) is False


def test_pending_trim_input_preempts_private_ai_chat() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    sessions.begin(UserId(42), ChatId(100))
    blocked = DirectChatTextFilter(sessions, (PendingInput(active=True),))
    available = DirectChatTextFilter(sessions, (PendingInput(active=False),))
    message = _message("1:05")

    assert asyncio.run(blocked(message, UserId(42), ChatId(100))) is False
    assert asyncio.run(available(message, UserId(42), ChatId(100))) is True


def test_group_plain_text_requires_active_direct_chat() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    filter_ = DirectChatTextFilter(sessions)
    user_id, chat_id = UserId(42), ChatId(-100)
    message = _message("Привет", chat_type="group")

    assert asyncio.run(filter_(message, user_id, chat_id)) is False
    sessions.begin(user_id, chat_id)
    assert asyncio.run(filter_(message, user_id, chat_id)) is True


def test_router_registers_commands_mention_and_guarded_text() -> None:
    router = build_direct_chat_router(Chat(), RussianPresenter(), AIConversationSessions())

    assert router.name == "direct_chat"
    assert len(router.message.handlers) == 7


def test_long_answers_are_split_below_telegram_limit() -> None:
    chunks = _split_message(("слово " * 1_500).strip())

    assert len(chunks) > 1
    assert all(0 < len(chunk) <= 3_900 for chunk in chunks)


def test_mention_filter_matches_only_this_bot_and_caches_username() -> None:
    filter_ = BotMentionFilter()
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="idivaibot")))

    assert asyncio.run(filter_(_message("просто текст"), bot)) is False
    assert asyncio.run(filter_(_message("@OtherBot привет"), bot)) is False
    assert asyncio.run(filter_(_message("@IDIVAIBOT привет"), bot)) is True
    assert asyncio.run(filter_.username(bot)) == "idivaibot"
    bot.get_me.assert_awaited_once()


def test_mention_filter_requires_telegram_username() -> None:
    filter_ = BotMentionFilter()
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username=None)))

    with pytest.raises(ValidationError):
        asyncio.run(filter_(_message("@idivaibot привет"), bot))


def test_mention_with_question_answers_and_empty_mention_opens_chat() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    chat = Chat()
    filter_ = BotMentionFilter()
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="idivaibot")))
    user_id, chat_id = UserId(42), ChatId(-100)
    question = _message("@idivaibot Как дела?", chat_type="group")
    opening = _message("@idivaibot", chat_type="group")

    asyncio.run(handle_mention(question, bot, filter_, chat, sessions, user_id, chat_id))
    asyncio.run(handle_mention(opening, bot, filter_, chat, sessions, user_id, chat_id))

    assert chat.calls[0][1] == "Как дела?"
    assert "Я здесь" in opening.answer.await_args.args[0]


def test_session_storage_evicts_bounds_and_expires_history() -> None:
    now = [0.0]
    modes = AIConversationSessions()
    sessions = DirectChatSessions(
        modes,
        ttl_seconds=10,
        max_sessions=1,
        max_messages=2,
        max_characters=5,
        monotonic=lambda: now[0],
    )
    first_user, second_user, chat_id = UserId(1), UserId(2), ChatId(100)
    sessions.begin(first_user, chat_id)
    sessions.begin(second_user, chat_id)
    sessions.record(second_user, chat_id, "abc", "def")
    sessions.record(second_user, chat_id, "x", "y")

    assert [item.text for item in sessions.history(second_user, chat_id)] == ["x", "y"]
    now[0] = 11
    assert sessions.history(second_user, chat_id) == ()


def test_empty_prompt_is_rejected_before_provider_call() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)

    with pytest.raises(ValidationError):
        asyncio.run(
            handle_chat_prompt(_message(" "), Chat(), sessions, UserId(42), ChatId(100), " ")
        )


def test_direct_chat_rejects_parallel_user_and_global_provider_load() -> None:
    sessions = DirectChatSessions(AIConversationSessions(), max_active_requests=1)
    first_user, second_user, chat_id = UserId(42), UserId(43), ChatId(100)
    sessions.begin_request(first_user, chat_id)

    with pytest.raises(LimitExceededError, match="already active"):
        sessions.begin_request(first_user, chat_id)
    with pytest.raises(LimitExceededError, match="capacity"):
        sessions.begin_request(second_user, chat_id)

    sessions.end_request(first_user, chat_id)
    sessions.begin_request(second_user, chat_id)
    sessions.end_request(second_user, chat_id)


def test_direct_chat_releases_admission_after_provider_failure() -> None:
    class FailingChat:
        async def answer(self, history, prompt):
            raise RuntimeError("provider failed")

    sessions = DirectChatSessions(AIConversationSessions(), max_active_requests=1)
    user_id, chat_id = UserId(42), ChatId(100)
    with pytest.raises(RuntimeError, match="provider failed"):
        asyncio.run(
            handle_chat_prompt(
                _message("Привет"),
                FailingChat(),  # type: ignore[arg-type]
                sessions,
                user_id,
                chat_id,
                "Привет",
            )
        )

    sessions.begin_request(user_id, chat_id)
    sessions.end_request(user_id, chat_id)


def test_unbroken_long_answer_uses_hard_telegram_chunks() -> None:
    chunks = _split_message("x" * 8_000)

    assert [len(chunk) for chunk in chunks] == [3_900, 3_900, 200]


def test_group_reply_to_diva_starts_chat_without_command() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    filter_ = GroupReplyToDivaFilter(sessions)
    bot = SimpleNamespace(id=777)
    diva_message = SimpleNamespace(from_user=SimpleNamespace(id=777, is_bot=True))
    user_id, chat_id = UserId(42), ChatId(-100)
    reply = _message(
        "Объясни это проще",
        chat_type="group",
        reply_to_message=diva_message,
    )

    assert asyncio.run(filter_(reply, bot, user_id, chat_id)) is True


def test_group_reply_filter_ignores_other_bot_urls_and_material_mode() -> None:
    modes = AIConversationSessions()
    sessions = DirectChatSessions(modes)
    filter_ = GroupReplyToDivaFilter(sessions)
    bot = SimpleNamespace(id=777)
    other_bot_message = SimpleNamespace(from_user=SimpleNamespace(id=888, is_bot=True))
    user_id, chat_id = UserId(42), ChatId(-100)

    assert (
        asyncio.run(
            filter_(
                _message("Привет", chat_type="group", reply_to_message=other_bot_message),
                bot,
                user_id,
                chat_id,
            )
        )
        is False
    )
    diva_message = SimpleNamespace(from_user=SimpleNamespace(id=777, is_bot=True))
    assert (
        asyncio.run(
            filter_(
                _message(
                    "https://example.com",
                    chat_type="group",
                    reply_to_message=diva_message,
                ),
                bot,
                user_id,
                chat_id,
            )
        )
        is False
    )
    modes.begin(
        user_id,
        chat_id,
        ConversationKind.COMMENTS,
        UUID("00000000-0000-4000-8000-000000000001"),
    )
    assert (
        asyncio.run(
            filter_(
                _message("Что думают люди?", chat_type="group", reply_to_message=diva_message),
                bot,
                user_id,
                chat_id,
            )
        )
        is False
    )
