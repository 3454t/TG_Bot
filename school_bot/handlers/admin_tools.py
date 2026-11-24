import logging
from datetime import timedelta

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from database.repo import session
from handlers.admin_common import IsAdmin, IsSuperAdmin
from handlers.common import send_long
from services.scheduler import digest_text, run_backup, run_cleanup
from services.schedule import next_school_days, today_msk

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())


@router.message(Command("digest"))
async def cmd_digest(message: Message) -> None:
    """Присылает вам вечернюю сводку на ближайший учебный день (для проверки)."""
    day = next_school_days(today_msk() + timedelta(days=1), 1)[0]
    async with session() as db:
        text = await digest_text(db, message.from_user.id, day)
    if not text:
        await message.answer(
            "Для вас сводка пуста: зарегистрируйтесь через /start "
            "(как ученик, родитель или учитель).")
        return
    await send_long(message, text)


@router.message(Command("cleanup"), IsSuperAdmin())
async def cmd_cleanup(message: Message) -> None:
    removed = await run_cleanup()
    dest = await run_backup()
    await message.answer(
        f"✅ Удалено старых замен: {removed}.\n"
        f"Копия базы: <code>{dest.name}</code> (папка backups рядом с базой).")
