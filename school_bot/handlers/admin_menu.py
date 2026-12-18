import html
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import SUPER_ADMIN_IDS
from database.admin_repo import get_stats
from database.repo import log_action, session
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send, send_long
from keyboards.admin import admin_menu_kb as base_admin_menu_kb, back_admin_kb

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

TITLE = "⚙️ <b>Админ-панель</b>\nВыберите раздел:"
ROLE_LABELS = {"student": "учеников", "parent": "родителей",
               "teacher": "учителей"}
PAGE_SIZE = 8


def admin_menu_kb(is_super):
    markup = base_admin_menu_kb(is_super)
    builder = InlineKeyboardBuilder()
    builder.button(text="Права учителей", callback_data="adm:tr:list:0")
    markup.inline_keyboard.insert(-1, builder.as_markup().inline_keyboard[0])
    return markup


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


@router.callback_query(F.data.regexp(r"^adm:tr:list:\d+$"))
async def teacher_rights_list(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    page = int(callback.data.rsplit(":", 1)[1])
    async with session() as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM teacher_links WHERE status = 'approved'")
        total = (await cur.fetchone())[0]
        page = min(page, max(0, (total - 1) // PAGE_SIZE))
        cur = await db.execute(
            "SELECT tl.user_id, t.full_name FROM teacher_links tl "
            "JOIN teachers t ON t.id = tl.teacher_id "
            "WHERE tl.status = 'approved' ORDER BY t.full_name, tl.user_id "
            "LIMIT ? OFFSET ?", (PAGE_SIZE, page * PAGE_SIZE))
        rows = await cur.fetchall()
    kb = InlineKeyboardBuilder()
    for row in rows:
        label = f"{row['full_name'][:70]} — ID {row['user_id']}"
        kb.button(text=label, callback_data=f"adm:tr:ask:{row['user_id']}:{page}")
    if page:
        kb.button(text="Назад", callback_data=f"adm:tr:list:{page - 1}")
    if (page + 1) * PAGE_SIZE < total:
        kb.button(text="Далее", callback_data=f"adm:tr:list:{page + 1}")
    kb.button(text="В админ-панель", callback_data="adm:menu")
    kb.adjust(1)
    text = (f"<b>Права учителей</b>\nПодтверждённых аккаунтов: {total}.\n"
            "Выберите аккаунт для отзыва прав.\n"
            f"Страница {page + 1} из {max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)}.")
    if not total:
        text = "Подтверждённых учительских аккаунтов нет."
    await callback.answer()
    await edit_or_send(callback, text, kb.as_markup())


@router.callback_query(F.data.regexp(r"^adm:tr:ask:\d+:\d+$"))
async def teacher_rights_ask(callback: CallbackQuery, state: FSMContext):
    user_id, page = map(int, callback.data.split(":")[-2:])
    async with session() as db:
        cur = await db.execute(
            "SELECT tl.teacher_id, tl.created_at, t.full_name "
            "FROM teacher_links tl JOIN teachers t ON t.id = tl.teacher_id "
            "WHERE tl.user_id = ? AND tl.status = 'approved'", (user_id,))
        row = await cur.fetchone()
    if row is None:
        await callback.answer("Подтверждение уже снято", show_alert=True)
        return
    await state.clear()
    await state.update_data(teacher_revoke=[user_id, row['teacher_id'], row['created_at']])
    kb = InlineKeyboardBuilder()
    kb.button(text="Отозвать права", callback_data=f"adm:tr:revoke:{user_id}:{page}")
    kb.button(text="Отмена", callback_data=f"adm:tr:list:{page}")
    kb.adjust(1)
    await callback.answer()
    await edit_or_send(
        callback,
        f"Отозвать подтверждение учителя <b>{html.escape(row['full_name'])}</b> "
        f"у аккаунта <code>{user_id}</code>?\n\n"
        "Пользователь, подписки, права администратора и школьное расписание "
        "сохранятся. Подтверждение учителя будет снято.", kb.as_markup())


@router.callback_query(F.data.regexp(r"^adm:tr:revoke:\d+:\d+$"))
async def teacher_rights_revoke(callback: CallbackQuery, state: FSMContext):
    user_id, page = map(int, callback.data.split(":")[-2:])
    data = await state.get_data()
    pending = data.get('teacher_revoke')
    if not pending or pending[0] != user_id:
        await callback.answer("Подтвердите действие заново через список учителей", show_alert=True)
        return
    async with session() as db:
        cur = await db.execute(
            "UPDATE teacher_links SET status = 'rejected', confirmed_by = ? "
            "WHERE user_id = ? AND teacher_id = ? AND created_at = ? "
            "AND status = 'approved'",
            (callback.from_user.id, user_id, pending[1], pending[2]))
        changed = cur.rowcount
        if changed:
            await log_action(db, callback.from_user.id, 'teacher_rights_revoked',
                             f'user={user_id}, teacher_id={pending[1]}')
        await db.commit()
    await state.clear()
    kb = InlineKeyboardBuilder()
    kb.button(text="К списку учителей", callback_data=f"adm:tr:list:{page}")
    await callback.answer("Права отозваны" if changed else "Запись уже изменена")
    await edit_or_send(
        callback,
        "Подтверждение учителя отозвано. Расписание и аккаунт сохранены."
        if changed else "Запись уже изменена. Обновите список учителей.",
        kb.as_markup())
