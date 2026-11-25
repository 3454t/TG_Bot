import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BotCommandScopeChat, CallbackQuery, Message,
                           MessageOriginUser)

from config import SUPER_ADMIN_IDS
from database.admin_repo import (add_admin, admin_exists, get_admins,
                                 get_recent_actions, remove_admin)
from database.repo import log_action, session
from handlers.admin_common import (ADMIN_COMMANDS, USER_COMMANDS,
                                   IsSuperAdmin, display_name)
from handlers.common import edit_or_send, send_long
from keyboards.admin import (admins_kb, back_admin_kb, cancel_kb,
                             confirm_remove_admin_kb)

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsSuperAdmin())
router.callback_query.filter(IsSuperAdmin())

ACTION_LABELS = {
    "admin_added": "добавлен админ",
    "admin_removed": "удалён админ",
    "teacher_link_approved": "подтверждён учитель",
    "teacher_link_rejected": "отклонён учитель",
    "sub_added": "добавлена замена",
    "sub_edited": "изменена замена",
    "sub_deleted": "удалена замена",
    "nsd_added": "добавлен неучебный день",
    "nsd_deleted": "удалён неучебный день",
    "lesson_edited": "изменён урок в расписании",
    "lesson_deleted": "удалён урок из расписания",
    "support_answered": "ответ на обращение",
}


class AddAdmin(StatesGroup):
    waiting = State()


async def show_admins(target, bot: Bot) -> None:
    async with session() as db:
        admins = await get_admins(db)
    rows = []
    for admin in admins:
        if admin["telegram_id"] in SUPER_ADMIN_IDS:
            continue
        name = await display_name(bot, admin["telegram_id"])
        rows.append((admin["telegram_id"], name))

    lines = ["👥 <b>Администраторы</b>", "Суперадмины:"]
    for super_id in sorted(SUPER_ADMIN_IDS):
        name = await display_name(bot, super_id)
        lines.append(f"• {html.escape(name)} — <code>{super_id}</code>")
    lines.append("Список суперадминов изменяется в .env.")
    if rows:
        lines.append("\nАдмины:")
        for admin_id, name in rows:
            lines.append(f"• {html.escape(name)} — <code>{admin_id}</code>")
    else:
        lines.append("\nДополнительных админов пока нет.")
    lines.append("\nНажмите на имя внизу, чтобы удалить админа.")
    await edit_or_send(target, "\n".join(lines), admins_kb(rows))


@router.callback_query(F.data == "adm:admins")
async def open_admins(callback: CallbackQuery, state: FSMContext,
                      bot: Bot) -> None:
    await state.clear()
    await callback.answer()
    await show_admins(callback, bot)


@router.callback_query(F.data == "adm:aadd")
async def ask_new_admin(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(AddAdmin.waiting)
    await edit_or_send(
        callback,
        "Как добавить админа:\n"
        "1. Отправьте его числовой Telegram ID, или\n"
        "2. Перешлите сюда любое его сообщение.\n\n"
        "Важно: человек должен хотя бы один раз нажать /start в этом боте, "
        "иначе бот не сможет ему писать.",
        cancel_kb("adm:admins"),
    )


@router.message(AddAdmin.waiting)
async def receive_new_admin(message: Message, state: FSMContext,
                            bot: Bot) -> None:
    if message.from_user is None:
        return
    actor_id = message.from_user.id
    new_id = None
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        new_id = origin.sender_user.id
    elif origin is not None:
        await message.answer(
            "Не удалось определить пользователя: он скрыл профиль при "
            "пересылке. Отправьте его числовой Telegram ID.")
        return
    elif message.text and message.text.strip().isdigit():
        new_id = int(message.text.strip())

    if new_id is None or new_id <= 0:
        await message.answer(
            "Отправьте число (Telegram ID) или перешлите сообщение "
            "пользователя.")
        return
    if new_id in SUPER_ADMIN_IDS:
        await message.answer("Этот пользователь уже суперадмин.")
        return

    async with session() as db:
        if await admin_exists(db, new_id):
            await message.answer("Этот пользователь уже админ.")
            return
        await add_admin(db, new_id, actor_id)
        await log_action(
            db, actor_id, "admin_added", f"id={new_id}")
        await db.commit()

    await state.clear()
    note = ""
    try:
        await bot.send_message(
            new_id,
            "✅ Вам выданы права администратора. Откройте панель: /admin")
        await bot.set_my_commands(
            ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=new_id))
    except TelegramAPIError as error:
        logger.warning("Не удалось уведомить нового админа %s: %s",
                       new_id, error)
        note = ("\n\n⚠️ Написать ему не получилось: возможно, он ещё не "
                "нажимал /start в боте. Права при этом выданы.")
    await message.answer(
        f"✅ Админ добавлен: <code>{new_id}</code>.{note}")
    await show_admins(message, bot)


@router.callback_query(F.data.startswith("adm:adel:"))
async def confirm_remove(callback: CallbackQuery, bot: Bot) -> None:
    data = callback.data
    if data is None:
        await callback.answer()
        return
    try:
        admin_id = int(data.split(":")[2])
    except (IndexError, ValueError):
        await callback.answer(
            "Некорректная кнопка. Откройте /admin заново.", show_alert=True)
        return
    if admin_id in SUPER_ADMIN_IDS:
        await callback.answer(
            "Права суперадмина изменяются только в .env.", show_alert=True)
        return
    await callback.answer()
    name = await display_name(bot, admin_id)
    await edit_or_send(
        callback,
        f"Удалить права админа у {html.escape(name)} "
        f"(<code>{admin_id}</code>)?",
        confirm_remove_admin_kb(admin_id),
    )


@router.callback_query(F.data.startswith("adm:adely:"))
async def remove_confirmed(callback: CallbackQuery, bot: Bot) -> None:
    data = callback.data
    if data is None:
        await callback.answer()
        return
    try:
        admin_id = int(data.split(":")[2])
    except (IndexError, ValueError):
        await callback.answer(
            "Некорректная кнопка. Откройте /admin заново.", show_alert=True)
        return
    if admin_id in SUPER_ADMIN_IDS:
        await callback.answer(
            "Права суперадмина изменяются только в .env.", show_alert=True)
        return
    async with session() as db:
        await remove_admin(db, admin_id)
        await log_action(
            db, callback.from_user.id, "admin_removed", f"id={admin_id}")
        await db.commit()
    try:
        await bot.set_my_commands(
            USER_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
    except TelegramAPIError:
        pass
    await callback.answer("Админ удалён")
    await show_admins(callback, bot)


@router.callback_query(F.data == "adm:journal")
async def show_journal(callback: CallbackQuery) -> None:
    await callback.answer()
    async with session() as db:
        rows = await get_recent_actions(db, 30)
    if not rows:
        await edit_or_send(
            callback, "📜 Журнал пока пуст.", back_admin_kb())
        return
    lines = ["📜 <b>Последние 30 действий</b>\n"]
    for row in rows:
        label = ACTION_LABELS.get(row["action"], row["action"])
        details = f": {html.escape(row['details'])}" if row["details"] else ""
        lines.append(
            f"{row['created_at'][5:16]} | админ {row['admin_id']} | "
            f"{label}{details}")
    if isinstance(callback.message, Message):
        await send_long(callback.message, "\n".join(lines), back_admin_kb())
