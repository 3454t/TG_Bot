import asyncio
import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)
_screens: dict[int, list[int]] = {}
_locks: dict[int, asyncio.Lock] = {}


def split_text(text: str, limit: int = 4000) -> list[str]:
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


async def _render(message: Message, chunks: list[str],
                  reply_markup: InlineKeyboardMarkup | None) -> None:
    bot = message.bot
    if bot is None:
        raise RuntimeError("Message is not bound to a Bot instance")

    chat_id = message.chat.id
    lock = _locks.setdefault(chat_id, asyncio.Lock())
    async with lock:
        old_ids = list(_screens.get(chat_id, []))
        # Only adopt messages sent by this bot, never user messages.
        if (not old_ids and message.from_user is not None
                and message.from_user.id == bot.id):
            old_ids = [message.message_id]
        new_ids: list[int] = []
        _screens[chat_id] = new_ids
        completed = False
        try:
            for index, text in enumerate(chunks):
                markup = reply_markup if index == len(chunks) - 1 else None
                old_id = old_ids[index] if index < len(old_ids) else None
                if old_id is not None:
                    try:
                        await bot.edit_message_text(
                            chat_id=chat_id, message_id=old_id,
                            text=text, reply_markup=markup)
                    except TelegramBadRequest as error:
                        detail = str(error).lower()
                        if "message is not modified" in detail:
                            new_ids.append(old_id)
                            continue
                        if not any(reason in detail for reason in (
                            "message to edit not found",
                            "message can't be edited",
                        )):
                            raise
                    else:
                        new_ids.append(old_id)
                        continue
                sent = await message.answer(text, reply_markup=markup)
                new_ids.append(sent.message_id)
            for old_id in old_ids[len(chunks):]:
                try:
                    await bot.delete_message(
                        chat_id=chat_id, message_id=old_id)
                except TelegramBadRequest as error:
                    logger.warning("Cannot delete old UI message %s: %s",
                                   old_id, error)
            completed = True
        finally:
            # Preserve unprocessed IDs only if a request fails midway.
            if not completed:
                for old_id in old_ids[len(new_ids):]:
                    if old_id not in new_ids:
                        new_ids.append(old_id)


async def edit_or_send(target, text: str,
                       reply_markup: InlineKeyboardMarkup | None = None) -> None:
    message = target.message if isinstance(target, CallbackQuery) else target
    if not isinstance(message, Message):
        raise ValueError("UI message is inaccessible")
    await _render(message, split_text(text), reply_markup)


async def send_long(message: Message, text: str,
                    reply_markup: InlineKeyboardMarkup | None = None) -> None:
    await _render(message, split_text(text), reply_markup)
