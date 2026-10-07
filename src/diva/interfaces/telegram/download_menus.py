"""Shared button-first menus for URL media downloads."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from diva.core.identifiers import OperationId


def link_actions_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 Скачать видео", callback_data="l:v"),
                InlineKeyboardButton(
                    text="🎧 Скачать аудио",
                    callback_data="l:a",
                ),
            ],
            [
                InlineKeyboardButton(text="📝 Субтитры", callback_data="l:s"),
                InlineKeyboardButton(text="💬 Комментарии", callback_data="l:m"),
            ],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def completed_download_keyboard(operation_id: OperationId) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="↩️ Вернуться к этой ссылке",
                    callback_data=f"l:r:{operation_id}",
                )
            ]
        ]
    )


def video_quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📱 480p", callback_data="l:v:480"),
                InlineKeyboardButton(text="📺 720p", callback_data="l:v:720"),
                InlineKeyboardButton(text="🖥 1080p", callback_data="l:v:1080"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:b")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def video_delivery_keyboard(height: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬇️ Скачать полностью",
                    callback_data=f"l:v:{height}:f",
                )
            ],
            [
                InlineKeyboardButton(
                    text="✂️ Обрезать фрагмент",
                    callback_data=f"l:v:{height}:t",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:v")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def audio_delivery_keyboard(bitrate_kbps: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬇️ Скачать полностью",
                    callback_data=f"l:a:{bitrate_kbps}:f",
                )
            ],
            [
                InlineKeyboardButton(
                    text="✂️ Обрезать фрагмент",
                    callback_data=f"l:a:{bitrate_kbps}:t",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:a")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )


def trim_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить обрезку", callback_data="l:c")]]
    )


def audio_quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎵 MP3 128", callback_data="l:a:128"),
                InlineKeyboardButton(text="🎵 MP3 192", callback_data="l:a:192"),
            ],
            [InlineKeyboardButton(text="💿 MP3 320", callback_data="l:a:320")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="l:b")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="l:c")],
        ]
    )
