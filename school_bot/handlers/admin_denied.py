from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from database.repo import is_admin, session

router = Router()


@router.callback_query(F.data.startswith("adm:"))
async def denied_callback(callback: CallbackQuery) -> None:
    async with session() as db:
        allowed = await is_admin(db, callback.from_user.id)
    if allowed:
        await callback.answer(
            "Этот раздел появится в следующей части.", show_alert=True)
    else:
        await callback.answer("Недостаточно прав", show_alert=True)


@router.message(Command("admin"))
async def denied_command(message: Message) -> None:
    await message.answer("У вас нет прав администратора.")
