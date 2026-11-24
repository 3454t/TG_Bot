import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.repo import log_action, now_str, session
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send
from keyboards.admin import cancel_kb
from keyboards.user import main_menu_kb

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

ROLE_NAMES = {"student": "ученик", "parent": "родитель", "teacher": "учитель"}


class SupportReply(StatesGroup):
    text = State()


def short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


async def show_list(target, answered: bool) -> None:
    cond = "sm.answer IS NOT NULL" if answered else "sm.answer IS NULL"
    async with session() as db:
        cur = await db.execute(
            "SELECT sm.id, sm.text, u.full_name FROM support_messages sm "
            "LEFT JOIN users u ON u.telegram_id = sm.user_id "
            f"WHERE {cond} ORDER BY sm.id DESC LIMIT 20")
        rows = await cur.fetchall()

    b = InlineKeyboardBuilder()
    for r in rows:
        name = r["full_name"] or "без имени"
        b.button(text=f"#{r['id']} · {short(name, 15)} · {short(r['text'], 25)}",
                 callback_data=f"adm:sp:v:{r['id']}")
    if answered:
        b.button(text="🆕 Новые", callback_data="adm:support")
    else:
        b.button(text="✅ Отвеченные", callback_data="adm:sp:all")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)

    title = "✅ Отвеченные обращения" if answered else "📨 Новые обращения"
    if rows:
        text = f"<b>{title}</b> (последние {len(rows)}):"
    else:
        text = f"<b>{title}</b>\nПока ничего нет."
    await edit_or_send(target, text, b.as_markup())


@router.callback_query(F.data == "adm:support")
async def open_new(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await show_list(callback, answered=False)


@router.callback_query(F.data == "adm:sp:all")
async def open_answered(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await show_list(callback, answered=True)


@router.callback_query(F.data.regexp(r"^adm:sp:v:\d+$"))
async def open_detail(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    sp_id = int(callback.data.split(":")[3])
    async with session() as db:
        cur = await db.execute(
            "SELECT sm.*, u.full_name, u.username, u.role "
            "FROM support_messages sm "
            "LEFT JOIN users u ON u.telegram_id = sm.user_id "
            "WHERE sm.id = ?", (sp_id,))
        row = await cur.fetchone()
    if row is None:
        await callback.answer("Обращение не найдено", show_alert=True)
        return

    who = html.escape(row["full_name"] or "без имени")
    if row["username"]:
        who += f" (@{html.escape(row['username'])})"
    role = ROLE_NAMES.get(row["role"], "—")
    lines = [
        f"📨 <b>Обращение #{sp_id}</b>",
        f"От: {who}, {role}",
        f"ID: <code>{row['user_id']}</code>",
        f"Дата: {row['created_at'][:16]}",
        "",
        html.escape(row["text"]),
    ]
    if row["answer"]:
        lines += ["", f"✅ <b>Ответ</b> ({row['answered_at'][:16]}, "
                      f"админ {row['answered_by']}):",
                  html.escape(row["answer"])]

    b = InlineKeyboardBuilder()
    if not row["answer"]:
        b.button(text="✉️ Ответить", callback_data=f"adm:sp:r:{sp_id}")
    b.button(text="⬅️ К списку",
             callback_data="adm:sp:all" if row["answer"] else "adm:support")
    b.adjust(1)
    await callback.answer()
    await edit_or_send(callback, "\n".join(lines), b.as_markup())


@router.callback_query(F.data.regexp(r"^adm:sp:r:\d+$"))
async def reply_start(callback: CallbackQuery, state: FSMContext) -> None:
    sp_id = int(callback.data.split(":")[3])
    async with session() as db:
        cur = await db.execute(
            "SELECT answer FROM support_messages WHERE id = ?", (sp_id,))
        row = await cur.fetchone()
    if row is None:
        await callback.answer("Обращение не найдено", show_alert=True)
        return
    if row["answer"]:
        await callback.answer("На это обращение уже ответили", show_alert=True)
        return
    await callback.answer()
    await state.set_state(SupportReply.text)
    await state.set_data({"sp_id": sp_id})
    await edit_or_send(
        callback,
        f"✉️ Напишите ответ на обращение #{sp_id} одним сообщением "
        "(до 1000 символов). Он сразу уйдёт пользователю.",
        cancel_kb(f"adm:sp:v:{sp_id}"))


@router.message(SupportReply.text, F.text)
async def reply_receive(message: Message, state: FSMContext,
                        bot: Bot) -> None:
    data = await state.get_data()
    sp_id = data.get("sp_id")
    text = message.text.strip()
    if sp_id is None:
        await state.clear()
        await message.answer("Сессия устарела. Откройте /admin")
        return
    if len(text) < 2 or len(text) > 1000:
        await message.answer(
            "Ответ должен быть от 2 до 1000 символов. Попробуйте ещё раз.")
        return

    async with session() as db:
        cur = await db.execute(
            "SELECT user_id, answer FROM support_messages WHERE id = ?",
            (sp_id,))
        row = await cur.fetchone()
    if row is None or row["answer"]:
        await state.clear()
        await message.answer("Обращение не найдено или уже отвечено.")
        return

    try:
        await bot.send_message(
            row["user_id"],
            f"📩 <b>Ответ администрации</b> на ваше обращение #{sp_id}:\n\n"
            f"{html.escape(text)}",
            reply_markup=main_menu_kb())
    except TelegramForbiddenError:
        async with session() as db:
            await db.execute(
                "UPDATE users SET bot_blocked = 1 WHERE telegram_id = ?",
                (row["user_id"],))
            await db.commit()
        await state.clear()
        await message.answer(
            "⚠️ Пользователь заблокировал бота, ответ не доставлен.")
        return
    except TelegramAPIError as error:
        logger.warning("Не удалось отправить ответ %s: %s", sp_id, error)
        await message.answer(
            "Не удалось отправить ответ (ошибка Telegram). "
            "Попробуйте ещё раз чуть позже.")
        return

    async with session() as db:
        await db.execute(
            "UPDATE support_messages SET answer = ?, answered_by = ?, "
            "answered_at = ? WHERE id = ?",
            (text, message.from_user.id, now_str(), sp_id))
        await log_action(
            db, message.from_user.id, "support_answered", f"#{sp_id}")
        await db.commit()
    await state.clear()

    b = InlineKeyboardBuilder()
    b.button(text="📨 К обращениям", callback_data="adm:support")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)
    await message.answer("✅ Ответ отправлен.", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("adm:sp:"))
async def stale_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Кнопка устарела. Откройте раздел заново: /admin", show_alert=True)
