import logging

from aiogram import Router
from aiogram.types import ChatMemberUpdated

from database.repo import session

logger = logging.getLogger(__name__)
router = Router()


@router.my_chat_member()
async def on_my_chat_member(event: ChatMemberUpdated) -> None:
    """Telegram сообщает, когда пользователь блокирует или разблокирует бота."""
    if event.chat.type != "private":
        return
    blocked = 1 if event.new_chat_member.status in ("kicked", "left") else 0
    async with session() as db:
        await db.execute(
            "UPDATE users SET bot_blocked = ? WHERE telegram_id = ?",
            (blocked, event.from_user.id))
        await db.commit()
    logger.info("Пользователь %s %s бота", event.from_user.id,
                "заблокировал" if blocked else "разблокировал")
