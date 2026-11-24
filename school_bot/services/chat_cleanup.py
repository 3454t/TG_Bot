import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, Message, TelegramObject

from handlers.common import _screens

logger = logging.getLogger(__name__)


class ChatCleanupMiddleware(BaseMiddleware):
    """Keep the latest user input and refresh the tracked UI in private chats."""

    def __init__(self) -> None:
        self._last_user_message: dict[int, int] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    async def _delete(self, bot: Bot, chat_id: int, message_id: int) -> None:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except (TelegramBadRequest, TelegramForbiddenError) as error:
            logger.warning("Cannot delete message %s in chat %s: %s",
                           message_id, chat_id, error)

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message):
            message = event
        elif isinstance(event, CallbackQuery):
            if not isinstance(event.message, Message):
                return await handler(event, data)
            message = event.message
        else:
            return await handler(event, data)

        if message.chat.type != ChatType.PRIVATE:
            return await handler(event, data)

        bot: Bot = data["bot"]
        chat_id = message.chat.id
        lock = self._locks.setdefault(chat_id, asyncio.Lock())
        async with lock:
            if isinstance(event, Message):
                previous_id = self._last_user_message.get(chat_id)
                self._last_user_message[chat_id] = event.message_id
                if previous_id is not None and previous_id != event.message_id:
                    await self._delete(bot, chat_id, previous_id)
                old_screen_ids = _screens.pop(chat_id, [])
                for message_id in old_screen_ids:
                    await self._delete(bot, chat_id, message_id)
            return await handler(event, data)
