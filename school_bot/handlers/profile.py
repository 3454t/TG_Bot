import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import MAX_CHILDREN
from database.repo import (delete_subscription, delete_user, get_admin_ids,
                           get_subscriptions, get_teacher_link, get_user,
                           save_support_message, session, toggle_user_flag)
from handlers.common import edit_or_send
from handlers.registration import WELCOME, Reg, show_classes
from keyboards.user import (back_menu_kb, confirm_reset_kb, delete_subs_kb,
                            main_menu_kb, profile_kb, role_kb)
from services.schedule import sub_label

logger = logging.getLogger(__name__)
router = Router()

ROLE_NAMES = {"student": "Ученик", "parent": "Родитель", "teacher": "Учитель"}
LINK_STATUS = {
    "pending": "ожидает подтверждения",
    "approved": "подтверждена",
    "rejected": "отклонена",
}


class Support(StatesGroup):
    waiting = State()


async def build_profile(db, user_id: int):
    user = await get_user(db, user_id)
    if user is None:
        return None
    subs = await get_subscriptions(db, user_id)
    link = await get_teacher_link(db, user_id)

    lines = [
        "👤 <b>Профиль</b>",
        f"Роль: <b>{ROLE_NAMES.get(user['role'], user['role'])}</b>",
    ]
    if link:
        status = LINK_STATUS.get(link["status"], link["status"])
        lines.append(
            f"Учитель: {html.escape(link['full_name'])} ({status})")
    if subs:
        lines.append("\nКлассы:")
        for sub in subs:
            line = f"• {html.escape(sub_label(sub))}"
            if sub["teacher_names"]:
                names = ", ".join(html.escape(n) for n in sub["teacher_names"])
                line += f"\n   Учителя: {names}"
            lines.append(line)
    else:
        lines.append("\nКлассы не выбраны.")

    on = "включены" if user["notifications_on"] else "выключены"
    digest = "включена" if user["evening_digest_on"] else "выключена"
    lines.append(f"\nУведомления: {on}")
    lines.append(f"Вечерняя сводка: {digest}")
    lines.append(f"Регистрация: {user['registered_at'][:10]}")

    can_add = (user["role"] in ("parent", "teacher")
               and len(subs) < MAX_CHILDREN)
    return "\n".join(lines), profile_kb(user, can_add, bool(subs))


async def show_profile(callback: CallbackQuery) -> None:
    async with session() as db:
        result = await build_profile(db, callback.from_user.id)
    if result is None:
        await edit_or_send(callback, WELCOME, role_kb())
        return
    text, keyboard = result
    await edit_or_send(callback, text, keyboard)


@router.callback_query(F.data.in_({"m:profile", "pf:open"}))
async def open_profile(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await show_profile(callback)


@router.callback_query(F.data.in_({"pf:notif", "pf:digest"}))
async def toggle_setting(callback: CallbackQuery) -> None:
    field = ("notifications_on" if callback.data == "pf:notif"
             else "evening_digest_on")
    async with session() as db:
        user = await get_user(db, callback.from_user.id)
        if user is None:
            await callback.answer(
                "Сначала зарегистрируйтесь: /start", show_alert=True)
            return
        value = await toggle_user_flag(db, callback.from_user.id, field)
        await db.commit()
    await callback.answer("Включено" if value else "Выключено")
    await show_profile(callback)


@router.callback_query(F.data == "pf:add")
async def add_child(callback: CallbackQuery, state: FSMContext) -> None:
    async with session() as db:
        user = await get_user(db, callback.from_user.id)
        subs = await get_subscriptions(db, callback.from_user.id)
    if user is None or user["role"] not in ("parent", "teacher"):
        await callback.answer(
            "Добавлять классы могут родители и учителя", show_alert=True)
        return
    if len(subs) >= MAX_CHILDREN:
        await callback.answer(
            f"Можно добавить не больше {MAX_CHILDREN} классов",
            show_alert=True)
        return
    await callback.answer()
    await state.set_state(Reg.wizard)
    await state.set_data({"mode": "add", "role": user["role"]})
    await show_classes(callback, "Выберите класс ребёнка:")


@router.callback_query(F.data == "pf:del")
async def delete_list(callback: CallbackQuery) -> None:
    async with session() as db:
        subs = await get_subscriptions(db, callback.from_user.id)
    if not subs:
        await callback.answer("Нет классов для удаления", show_alert=True)
        return
    await callback.answer()
    await edit_or_send(callback, "Какой класс удалить?", delete_subs_kb(subs))


@router.callback_query(F.data.startswith("pf:delone:"))
async def delete_one(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    async with session() as db:
        await delete_subscription(db, int(parts[2]), callback.from_user.id)
        await db.commit()
    await callback.answer("Класс удалён")
    await show_profile(callback)


@router.callback_query(F.data == "pf:reset")
async def reset_ask(callback: CallbackQuery) -> None:
    await callback.answer()
    await edit_or_send(
        callback,
        "⚠️ Все ваши данные (роль, классы, настройки) будут удалены, "
        "и вы пройдёте регистрацию заново. Продолжить?",
        confirm_reset_kb(),
    )


@router.callback_query(F.data == "pf:reset_yes")
async def reset_do(callback: CallbackQuery, state: FSMContext) -> None:
    async with session() as db:
        await delete_user(db, callback.from_user.id)
        await db.commit()
    await state.clear()
    await callback.answer("Данные удалены")
    await edit_or_send(callback, WELCOME, role_kb())


@router.callback_query(F.data == "pf:support")
async def support_start(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(Support.waiting)
    await edit_or_send(
        callback,
        "✉️ Напишите сообщение администрации одним сообщением "
        "(до 1000 символов), например вопрос по расписанию или замене.",
        back_menu_kb(),
    )


@router.message(Support.waiting, F.text)
async def support_receive(message: Message, state: FSMContext,
                          bot: Bot) -> None:
    text = message.text.strip()
    if len(text) < 3 or len(text) > 1000:
        await message.answer(
            "Сообщение должно быть от 3 до 1000 символов. Попробуйте ещё раз.")
        return

    async with session() as db:
        message_id = await save_support_message(
            db, message.from_user.id, text)
        await db.commit()
        admin_ids = await get_admin_ids(db)

    user = message.from_user
    header = (
        f"✉️ <b>Обращение #{message_id}</b>\n"
        f"От: {html.escape(user.full_name)}"
    )
    if user.username:
        header += f" (@{html.escape(user.username)})"
    header += f"\nID: <code>{user.id}</code>\n\n{html.escape(text)}"

    for admin_id in admin_ids:
        try:
            await bot.send_message(admin_id, header)
        except TelegramAPIError as error:
            logger.warning(
                "Не удалось отправить обращение админу %s: %s",
                admin_id, error)

    await state.clear()
    await message.answer(
        "✅ Сообщение отправлено администрации.", reply_markup=main_menu_kb())
