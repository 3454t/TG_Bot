import html
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import SUPER_ADMIN_IDS
from database.admin_repo import get_stats
from database.repo import session
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send, send_long
from keyboards.admin import admin_menu_kb, back_admin_kb

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

TITLE = "⚙️ <b>Админ-панель</b>\nВыберите раздел:"
ROLE_LABELS = {"student": "учеников", "parent": "родителей",
               "teacher": "учителей"}


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    await state.clear()
    is_super = message.from_user.id in SUPER_ADMIN_IDS
    await message.answer(TITLE, reply_markup=admin_menu_kb(is_super))


@router.callback_query(F.data == "adm:menu")
async def open_admin_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    is_super = callback.from_user.id in SUPER_ADMIN_IDS
    await edit_or_send(callback, TITLE, admin_menu_kb(is_super))


@router.callback_query(F.data == "adm:stats")
async def show_stats(callback: CallbackQuery) -> None:
    await callback.answer()
    async with session() as db:
        stats = await get_stats(db)

    roles = stats["roles"]
    lines = [
        "📊 <b>Статистика</b>",
        f"Всего пользователей: <b>{stats['total']}</b>",
        "• " + ", ".join(
            f"{ROLE_LABELS[r]}: {roles.get(r, 0)}" for r in ROLE_LABELS),
        f"Уведомления включены: {stats['notif_on']}",
        f"Заблокировали бота: {stats['blocked']}",
    ]
    links = stats["links"]
    if links:
        lines.append(
            "Заявки учителей: подтверждено "
            f"{links.get('approved', 0)}, ожидают {links.get('pending', 0)}, "
            f"отклонено {links.get('rejected', 0)}")

    lines.append("\n<b>По классам</b> (всего: ученики / родители / учителя):")
    for row in stats["classes"]:
        lines.append(
            f"{html.escape(row['name'])}: {row['total']} "
            f"({row['students']} / {row['parents']} / {row['teachers']})")
    lines.append(
        "\nРодитель с несколькими детьми учитывается в каждом классе, "
        "а в общем числе один раз.")

    if isinstance(callback.message, Message):
        await send_long(callback.message, "\n".join(lines), back_admin_kb())
