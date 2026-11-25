import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import BotCommand

from config import SUPER_ADMIN_IDS
from database.repo import is_admin, session

logger = logging.getLogger(__name__)

USER_COMMANDS = [
    BotCommand(command="start", description="Начать / регистрация"),
    BotCommand(command="menu", description="Главное меню"),
]
ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="admin", description="Админ-панель"),
]


class IsAdmin(BaseFilter):
    """Пропускает админов и всех суперадминов."""

    async def __call__(self, event) -> bool:
        user = getattr(event, "from_user", None)
        if user is None:
            return False
        async with session() as db:
            return await is_admin(db, user.id)


class IsSuperAdmin(BaseFilter):
    """Пропускает суперадминов, указанных в .env."""

    async def __call__(self, event) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and user.id in SUPER_ADMIN_IDS


async def display_name(bot: Bot, user_id: int) -> str:
    """Имя пользователя для подписи. Если Telegram не отдаёт, возвращает ID."""
    try:
        chat = await bot.get_chat(user_id)
    except TelegramAPIError:
        return f"ID {user_id}"
    name = chat.full_name or chat.first_name or str(user_id)
    if chat.username:
        name += f" (@{chat.username})"
    return name
