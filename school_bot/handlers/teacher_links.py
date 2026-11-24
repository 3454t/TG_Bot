import html
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.repo import (get_teacher_link, is_admin, log_action, session,
                           set_teacher_link_status)
from keyboards.user import main_menu_kb

logger = logging.getLogger(__name__)
router = Router()


def link_request_kb(user_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Подтвердить", callback_data=f"tl:ok:{user_id}")
    b.button(text="❌ Отклонить", callback_data=f"tl:no:{user_id}")
    b.adjust(2)
    return b.as_markup()


@router.callback_query(F.data.startswith("tl:"))
async def decide_teacher_link(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    action = parts[1]
    user_id = int(parts[2])

    async with session() as db:
        if not await is_admin(db, callback.from_user.id):
            await callback.answer("Недостаточно прав", show_alert=True)
            return
        link = await get_teacher_link(db, user_id)
        if link is None or link["status"] != "pending":
            await callback.answer(
                "Заявка уже обработана или удалена", show_alert=True)
            return
        status = "approved" if action == "ok" else "rejected"
        await set_teacher_link_status(
            db, user_id, status, callback.from_user.id)
        await log_action(
            db, callback.from_user.id, f"teacher_link_{status}",
            f"user={user_id}, teacher={link['full_name']}")
        await db.commit()
        teacher_name = link["full_name"]

    if status == "approved":
        verdict = "✅ Подтверждено"
        notice = (f"✅ Администратор подтвердил, что вы — "
                  f"<b>{html.escape(teacher_name)}</b>.\n"
                  "Теперь в расписании и уведомлениях вы увидите свои уроки.")
    else:
        verdict = "❌ Отклонено"
        notice = ("❌ Администратор отклонил заявку. "
                  "Обратитесь к администрации школы.")

    await callback.answer(verdict)
    original = html.escape(callback.message.text or "")
    try:
        await callback.message.edit_text(
            f"{original}\n\n{verdict}", reply_markup=None)
    except TelegramAPIError as error:
        logger.warning("Не удалось обновить сообщение заявки: %s", error)

    try:
        await callback.bot.send_message(
            user_id, notice, reply_markup=main_menu_kb())
    except TelegramAPIError as error:
        logger.warning("Не удалось уведомить учителя %s: %s", user_id, error)
