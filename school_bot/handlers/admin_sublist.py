import html
import logging
from collections import Counter
from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.repo import (get_teacher, get_teachers, log_action, now_str,
                           session)
from handlers.admin_common import IsAdmin
from handlers.admin_subs import fmt_date
from handlers.common import edit_or_send
from handlers.menu import parse_date
from keyboards.admin import (after_edit_kb, after_save_kb, cancel_kb,
                             confirm_delete_sub_kb, list_date_kb,
                             list_teacher_kb, sub_detail_kb, subs_list_kb)
from services.notifications import (notify_substitution_deleted,
                                    notify_substitution_updated)
from services.recipients import recipients_for_sub
from services.schedule import (_apply_sub, _item_from_lesson,
                               _item_from_sub_added, format_item, get_bells,
                               load_lessons, load_substitutions,
                               next_school_days, today_msk)

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

KIND_LABELS = {
    "cancel": "отмена", "change": "замена", "self_study": "самоподготовка",
    "add": "добавлен урок", "room": "замена кабинета",
}


class ListEdit(StatesGroup):
    text = State()


async def get_sub(db, sub_id: int):
    """Возвращает (замена, дата) или (None, None)."""
    cur = await db.execute(
        "SELECT date FROM substitutions WHERE id = ? AND status = 'active'",
        (sub_id,))
    row = await cur.fetchone()
    if row is None:
        return None, None
    d = date.fromisoformat(row["date"])
    for sub in await load_substitutions(db, d):
        if sub["id"] == sub_id:
            return sub, d
    return None, d


async def show_list(target, d: date, note: str = "") -> None:
    async with session() as db:
        subs = await load_substitutions(db, d)
    items = [
        (s["id"], f"{s['class_name']} · {s['lesson_no']} ур. · "
                  f"{KIND_LABELS.get(s['kind'], 'замена')}")
        for s in subs
    ]
    if subs:
        text = (f"📋 Замены на <b>{fmt_date(d)}</b>: {len(subs)}\n"
                "Выберите замену:")
    else:
        text = f"📋 На {fmt_date(d)} замен нет."
    if note:
        text = f"{note}\n\n{text}"
    await edit_or_send(target, text, subs_list_kb(items))


async def render_detail(db, sub: dict, d: date) -> str:
    bells = await get_bells(db)
    item = None
    if sub["base_lesson_id"]:
        found = await load_lessons(db, lesson_ids=[sub["base_lesson_id"]])
        if found:
            item = _apply_sub(_item_from_lesson(found[0], bells), sub)
    if item is None:
        item = _item_from_sub_added(sub, bells)
    recipients = await recipients_for_sub(db, sub, d)
    roles = Counter(recipients.values())
    lines = [
        f"🔎 <b>Замена #{sub['id']}</b>",
        f"Дата: <b>{fmt_date(d)}</b>",
        f"Класс: <b>{html.escape(sub['class_name'])}</b>",
        f"Тип: {KIND_LABELS.get(sub['kind'], 'замена')}",
        "",
        format_item(item),
        "",
        f"👥 Касается: {len(recipients)} (ученики {roles.get('student', 0)}, "
        f"родители {roles.get('parent', 0)}, учителя {roles.get('teacher', 0)})",
    ]
    if (sub["comment"] or "").startswith("Перенесён"):
        lines.append(
            "\n↔️ Это часть переноса урока. Вторую запись (отмену или "
            "добавленный урок) нужно изменять и удалять отдельно.")
    return "\n".join(lines)


async def show_detail(target, sub_id: int) -> bool:
    async with session() as db:
        sub, d = await get_sub(db, sub_id)
        if sub is None:
            return False
        text = await render_detail(db, sub, d)
    fields = ["comment"] if sub["kind"] == "cancel" else [
        "comment", "room", "teacher"]
    await edit_or_send(
        target, text, sub_detail_kb(sub_id, d.isoformat(), fields))
    return True


# ---------- Выбор даты и список ----------

@router.callback_query(F.data == "adm:sublist")
async def choose_date(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    dates = next_school_days(today_msk(), 5)
    await edit_or_send(
        callback, "📋 <b>Замены на дату</b>\nВыберите день:",
        list_date_kb(dates))


@router.callback_query(F.data == "adm:l:dx")
async def ask_date(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await state.set_state(ListEdit.text)
    await state.update_data(field="date")
    await edit_or_send(
        callback, "Введите дату: ДД.ММ или ДД.ММ.ГГГГ, например 02.12",
        cancel_kb("adm:sublist"))


@router.callback_query(F.data.startswith("adm:l:d:"))
async def date_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    try:
        d = date.fromisoformat(callback.data.split(":", 3)[3])
    except ValueError:
        await callback.answer("Некорректная дата", show_alert=True)
        return
    await callback.answer()
    await show_list(callback, d)


@router.callback_query(F.data.startswith("adm:l:v:"))
async def open_sub(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    sub_id = int(callback.data.split(":")[3])
    ok = await show_detail(callback, sub_id)
    if ok:
        await callback.answer()
    else:
        await callback.answer(
            "Замена не найдена (возможно, уже удалена)", show_alert=True)


# ---------- Правка ----------

@router.callback_query(F.data.regexp(r"^adm:l:e[cr]:\d+$"))
async def edit_text_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    field = "comment" if parts[2] == "ec" else "new_room"
    sub_id = int(parts[3])
    await state.clear()
    await state.set_state(ListEdit.text)
    await state.update_data(sub_id=sub_id, field=field)
    await callback.answer()
    if field == "comment":
        prompt = ("💬 Введите новый комментарий (до 300 символов). "
                  "Чтобы убрать комментарий, отправьте «-».")
    else:
        prompt = ("🚪 Введите номер кабинета (до 20 символов). "
                  "Чтобы убрать кабинет, отправьте «-».")
    await edit_or_send(callback, prompt, cancel_kb(f"adm:l:v:{sub_id}"))


@router.message(ListEdit.text, F.text)
async def receive_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    field = data.get("field")
    text = message.text.strip()

    if field == "date":
        d = parse_date(text, today_msk())
        if d is None:
            await message.answer(
                "Не получилось распознать дату. Введите её, например, "
                "так: 02.12 или 02.12.2026.")
            return
        await state.clear()
        await show_list(message, d)
        return

    sub_id = data.get("sub_id")
    if field not in ("comment", "new_room") or sub_id is None:
        await state.clear()
        await message.answer("Сессия устарела. Откройте /admin")
        return

    limit = 300 if field == "comment" else 20
    value = None if text in ("-", "0") else text[:limit]
    async with session() as db:
        sub, d = await get_sub(db, sub_id)
        if sub is None:
            await state.clear()
            await message.answer("Замена не найдена (возможно, удалена).")
            return
        await db.execute(
            f"UPDATE substitutions SET {field} = ?, updated_at = ? "
            "WHERE id = ?", (value, now_str(), sub_id))
        await log_action(
            db, message.from_user.id, "sub_edited", f"#{sub_id} {field}")
        await db.commit()
    await state.clear()
    await message.answer(
        "✅ Изменено. Хотите сообщить об этом пользователям?",
        reply_markup=after_edit_kb(sub_id, d.isoformat()))


@router.callback_query(F.data.regexp(r"^adm:l:et:\d+$"))
async def edit_teacher_start(callback: CallbackQuery,
                             state: FSMContext) -> None:
    await state.clear()
    sub_id = int(callback.data.split(":")[3])
    async with session() as db:
        teachers = await get_teachers(db)
    await callback.answer()
    await edit_or_send(
        callback, "🧑‍🏫 Выберите учителя для этой замены:",
        list_teacher_kb(teachers, sub_id))


@router.callback_query(F.data.startswith("adm:l:tp:"))
async def edit_teacher_apply(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    sub_id, teacher_id = int(parts[3]), int(parts[4])
    async with session() as db:
        sub, d = await get_sub(db, sub_id)
        if sub is None:
            await callback.answer("Замена не найдена", show_alert=True)
            return
        if teacher_id:
            if await get_teacher(db, teacher_id) is None:
                await callback.answer("Учитель не найден", show_alert=True)
                return
        await db.execute(
            "UPDATE substitutions SET new_teacher_id = ?, updated_at = ? "
            "WHERE id = ?", (teacher_id or None, now_str(), sub_id))
        await log_action(
            db, callback.from_user.id, "sub_edited", f"#{sub_id} teacher")
        await db.commit()
    await callback.answer("Изменено")
    await edit_or_send(
        callback, "✅ Изменено. Хотите сообщить об этом пользователям?",
        after_edit_kb(sub_id, d.isoformat()))


@router.callback_query(F.data.startswith("adm:l:nt:"))
async def notify_edit(callback: CallbackQuery, bot: Bot) -> None:
    sub_id = int(callback.data.split(":")[3])
    async with session() as db:
        sub, d = await get_sub(db, sub_id)
        if sub is None:
            await callback.answer("Замена не найдена", show_alert=True)
            return
        recipients = await recipients_for_sub(db, sub, d)
    sent = await notify_substitution_updated(bot, sub_id, recipients)
    await callback.answer(f"Уведомлено: {sent} из {len(recipients)}",
                          show_alert=True)


# ---------- Удаление ----------

@router.callback_query(F.data.regexp(r"^adm:l:dl:\d+$"))
async def delete_ask(callback: CallbackQuery) -> None:
    sub_id = int(callback.data.split(":")[3])
    await callback.answer()
    await edit_or_send(
        callback,
        "Удалить эту замену? Исходный урок вернётся в расписание.",
        confirm_delete_sub_kb(sub_id))


@router.callback_query(F.data.startswith("adm:l:dy:"))
async def delete_do(callback: CallbackQuery, bot: Bot) -> None:
    parts = callback.data.split(":")
    sub_id, notify = int(parts[3]), parts[4] == "1"
    async with session() as db:
        sub, d = await get_sub(db, sub_id)
        if sub is None:
            await callback.answer(
                "Замена не найдена (возможно, уже удалена)", show_alert=True)
            return
        recipients = await recipients_for_sub(db, sub, d)
        await db.execute(
            "UPDATE substitutions SET status = 'deleted', updated_at = ? "
            "WHERE id = ?", (now_str(), sub_id))
        await log_action(
            db, callback.from_user.id, "sub_deleted",
            f"#{sub_id} {d:%d.%m.%Y} {sub['class_name']} "
            f"урок {sub['lesson_no']}")
        await db.commit()

    note = "✅ Замена удалена, исходный урок восстановлен."
    if notify:
        sent = await notify_substitution_deleted(bot, sub, recipients)
        note += f"\n📨 Уведомлено: {sent} из {len(recipients)}."
    await callback.answer("Удалено")
    await show_list(callback, d, note)


@router.callback_query(F.data.startswith("adm:l:"))
async def stale_list_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Кнопка устарела. Откройте раздел заново: /admin", show_alert=True)
