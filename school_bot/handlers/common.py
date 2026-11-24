import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


def split_text(text: str, limit: int = 4000) -> list[str]:
    """Режет длинный текст по строкам на части не длиннее limit символов."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        if current and len(current) + len(line) + 1 > limit:
            chunks.append(current.rstrip("\n"))
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current.rstrip("\n"))
    return chunks or ["—"]


async def edit_or_send(target, text: str,
                       reply_markup: InlineKeyboardMarkup | None = None) -> None:
    """Для нажатия кнопки редактирует сообщение, для текста отправляет новое."""
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=reply_markup)
        except TelegramBadRequest as error:
            if "message is not modified" in str(error):
                return
            await target.message.answer(text, reply_markup=reply_markup)
    else:
        await target.answer(text, reply_markup=reply_markup)


async def send_long(message: Message, text: str,
                    reply_markup: InlineKeyboardMarkup | None = None) -> None:
    """Отправляет длинный текст несколькими сообщениями.
    Кнопки получает только последнее сообщение."""
    chunks = split_text(text)
    for index, chunk in enumerate(chunks):
        is_last = index == len(chunks) - 1
        await message.answer(
            chunk, reply_markup=reply_markup if is_last else None)
