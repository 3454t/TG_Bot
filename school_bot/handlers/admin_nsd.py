import html
import logging
from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.repo import get_class, get_classes, log_action, now_str, session
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send
from handlers.menu import parse_date
from keyboards.admin import (back_admin_kb, cancel_kb, nsd_class_kb,
                             nsd_confirm_delete_kb, nsd_detail_kb,
                             nsd_list_kb, nsd_preview_kb, nsd_reason_kb,
                             nsd_scope_kb, nsd_to_kb, skip_kb)
from services.notifications import notify_non_school
from services.recipients import nsd_recipients
from services.schedule import today_msk

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

REASONS = ["Каникулы", "Праздничный день", "Выходной день", "ЕГЭ", "ОГЭ",
           "Дистанционное обучение"]
MAX_DAYS = 120


class NsdWiz(StatesGroup):
    flow = State()
    text = State()


def fmt_range(date_from: str, date_to: str) -> str:
    a, b = date.fromisoformat(date_from), date.fromisoformat(date_to)
    if a == b:
        return f"{a:%d.%m.%Y}"
    return f"{a:%d.%m}–{b:%d.%m.%Y}"


async def need(callback: CallbackQuery, state: FSMContext, *keys):
    data = await state.get_data()
    if any(k not in data for k in keys):
        await callback.answer(
            "Сессия устарела. Откройте раздел заново: /admin",
            show_alert=True)
        return None
    return data


# ---------- Список ----------

async def show_nsd_list(target, note: str = "") -> None:
    async with session() as db:
        cur = await db.execute(
            "SELECT n.id, n.date_from, n.date_to, n.reason, "
            "c.name AS class_name FROM non_school_days n "
            "LEFT JOIN classes c ON c.id = n.class_id "
            "WHERE n.date_to >= ? ORDER BY n.date_from, n.id",
            (today_msk().isoformat(),))
        rows = await cur.fetchall()
    items = []
    for r in rows:
        label = f"{fmt_range(r['date_from'], r['date_to'])} · {r['reason']}"
        if r["class_name"]:
            label += f" · {r['class_name']}"
        items.append((r["id"], label))
    text = ("🚫 <b>Неучебные дни</b>\n"
            + ("Выберите запись или добавьте новую:" if items
               else "Предстоящих неучебных дней нет."))
    if note:
        text = f"{note}\n\n{text}"
    await edit_or_send(target, text, nsd_list_kb(items))


@router.callback_query(F.data == "adm:nsd")
async def open_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await show_nsd_list(callback)


@router.callback_query(F.data.startswith("adm:n:v:"))
async def open_detail(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    nsd_id = int(callback.data.split(":")[3])
    async with session() as db:
        cur = await db.execute(
            "SELECT n.*, c.name AS class_name FROM non_school_days n "
            "LEFT JOIN classes c ON c.id = n.class_id WHERE n.id = ?",
            (nsd_id,))
        row = await cur.fetchone()
    if row is None:
        await callback.answer("Запись не найдена", show_alert=True)
        return
    lines = [
        "🚫 <b>Неучебный день</b>",
        f"Причина: {html.escape(row['reason'])}",
        f"Период: {fmt_range(row['date_from'], row['date_to'])}",
        "Для кого: " + (f"класс {html.escape(row['class_name'])}"
                        if row["class_name"] else "вся школа"),
    ]
    if row["comment"]:
        lines.append(f"Комментарий: {html.escape(row['comment'])}")
    lines.append("Уведомление: " + ("отправлялось" if row["announced"]
                                    else "не отправлялось"))
    await callback.answer()
    await edit_or_send(callback, "\n".join(lines), nsd_detail_kb(nsd_id))


@router.callback_query(F.data.regexp(r"^adm:n:dl:\d+$"))
async def delete_ask(callback: CallbackQuery) -> None:
    nsd_id = int(callback.data.split(":")[3])
    await callback.answer()
    await edit_or_send(
        callback, "Удалить эту запись? Дни снова станут обычными учебными.",
        nsd_confirm_delete_kb(nsd_id))


@router.callback_query(F.data.startswith("adm:n:dy:"))
async def delete_do(callback: CallbackQuery) -> None:
    nsd_id = int(callback.data.split(":")[3])
    async with session() as db:
        cur = await db.execute(
            "SELECT date_from, date_to, reason FROM non_school_days "
            "WHERE id = ?", (nsd_id,))
        row = await cur.fetchone()
        if row is None:
            await callback.answer("Запись уже удалена", show_alert=True)
            return
        await db.execute(
            "DELETE FROM non_school_days WHERE id = ?", (nsd_id,))
        await log_action(
            db, callback.from_user.id, "nsd_deleted",
            f"{fmt_range(row['date_from'], row['date_to'])} {row['reason']}")
        await db.commit()
    await callback.answer("Удалено")
    await show_nsd_list(callback, "✅ Запись удалена.")


# ---------- Добавление ----------

@router.callback_query(F.data == "adm:n:new")
async def start_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(NsdWiz.flow)
    await state.set_data({"started": True})
    await callback.answer()
    await edit_or_send(
        callback, "➕ <b>Новый неучебный день</b>\nВыберите причину:",
        nsd_reason_kb(REASONS))


async def ask_from(target, state: FSMContext) -> None:
    await state.set_state(NsdWiz.text)
    await state.update_data(awaiting="from")
    await edit_or_send(
        target,
        "С какой даты? Введите ДД.ММ или ДД.ММ.ГГГГ, например 28.12",
        cancel_kb("adm:nsd"))


@router.callback_query(F.data.startswith("adm:n:r:"))
async def reason_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    if await need(callback, state, "started") is None:
        return
    arg = callback.data.split(":")[3]
    await callback.answer()
    if arg == "other":
        await state.set_state(NsdWiz.text)
        await state.update_data(awaiting="reason")
        await edit_or_send(
            callback, "✏️ Введите причину (до 60 символов):",
            cancel_kb("adm:nsd"))
        return
    try:
        reason = REASONS[int(arg)]
    except (ValueError, IndexError):
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    await state.update_data(reason=reason)
    await ask_from(callback, state)


async def ask_to(target, state: FSMContext) -> None:
    await state.set_state(NsdWiz.text)
    await state.update_data(awaiting="to")
    await edit_or_send(
        target,
        "По какую дату включительно? Введите дату или нажмите "
        "«Только один день».", nsd_to_kb())


async def ask_scope(target, state: FSMContext) -> None:
    await state.set_state(NsdWiz.flow)
    await edit_or_send(target, "Для кого действует?", nsd_scope_kb())


async def ask_comment(target, state: FSMContext) -> None:
    await state.set_state(NsdWiz.text)
    await state.update_data(awaiting="comment")
    await edit_or_send(
        target,
        "💬 Введите комментарий (до 300 символов), например «Уроков нет, "
        "приходите к 10:00», или нажмите «Без комментария».",
        skip_kb("adm:n:cm:skip", "Без комментария"))


async def show_nsd_preview(target, state: FSMContext) -> None:
    data = await state.get_data()
    async with session() as db:
        recipients = await nsd_recipients(db, data["class_id"])
    scope = (f"класс {html.escape(data['class_name'])}"
             if data["class_id"] else "вся школа")
    lines = [
        "📝 <b>Проверьте запись</b>",
        f"Причина: <b>{html.escape(data['reason'])}</b>",
        f"Период: {fmt_range(data['date_from'], data['date_to'])}",
        f"Для кого: {scope}",
    ]
    if data.get("comment"):
        lines.append(f"Комментарий: {html.escape(data['comment'])}")
    lines.append(f"\n👥 Получатели уведомления: <b>{len(recipients)}</b>")
    await state.set_state(NsdWiz.flow)
    await edit_or_send(target, "\n".join(lines), nsd_preview_kb())


@router.message(NsdWiz.text, F.text)
async def receive_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    awaiting = data.get("awaiting")
    text = message.text.strip()

    if awaiting == "reason":
        if len(text) < 2:
            await message.answer("Слишком коротко. Введите причину ещё раз.")
            return
        await state.update_data(reason=text[:60])
        await ask_from(message, state)

    elif awaiting == "from":
        d = parse_date(text, today_msk())
        if d is None:
            await message.answer(
                "Не получилось распознать дату. Пример: 28.12 или 28.12.2026.")
            return
        await state.update_data(date_from=d.isoformat())
        await ask_to(message, state)

    elif awaiting == "to":
        d = parse_date(text, today_msk())
        start = date.fromisoformat(data["date_from"])
        if d is None:
            await message.answer(
                "Не получилось распознать дату. Пример: 08.01 или 08.01.2027.")
            return
        if d < start:
            await message.answer(
                "Конец периода не может быть раньше начала. Введите дату ещё раз.")
            return
        if (d - start).days > MAX_DAYS:
            await message.answer(
                f"Период слишком длинный (максимум {MAX_DAYS} дней). "
                "Введите дату ещё раз или разбейте период на части.")
            return
        await state.update_data(date_to=d.isoformat())
        await ask_scope(message, state)

    elif awaiting == "comment":
        await state.update_data(comment=text[:300])
        await show_nsd_preview(message, state)

    else:
        await state.clear()
        await message.answer("Сессия устарела. Откройте /admin")


@router.callback_query(F.data == "adm:n:to1")
async def one_day(callback: CallbackQuery, state: FSMContext) -> None:
    data = await need(callback, state, "date_from")
    if data is None or data.get("awaiting") != "to":
        if data is not None:
            await callback.answer("Кнопка устарела", show_alert=True)
        return
    await callback.answer()
    await state.update_data(date_to=data["date_from"])
    await ask_scope(callback, state)


@router.callback_query(F.data.startswith("adm:n:s:"))
async def scope_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    if await need(callback, state, "date_to") is None:
        return
    arg = callback.data.split(":")[3]
    await callback.answer()
    if arg == "all":
        await state.update_data(class_id=None, class_name=None)
        await ask_comment(callback, state)
    else:
        async with session() as db:
            classes = await get_classes(db)
        await edit_or_send(
            callback, "Выберите класс:", nsd_class_kb(classes))


@router.callback_query(F.data.startswith("adm:n:c:"))
async def class_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    if await need(callback, state, "date_to") is None:
        return
    async with session() as db:
        cls = await get_class(db, int(callback.data.split(":")[3]))
    if cls is None:
        await callback.answer("Класс не найден", show_alert=True)
        return
    await callback.answer()
    await state.update_data(class_id=cls["id"], class_name=cls["name"])
    await ask_comment(callback, state)


@router.callback_query(F.data == "adm:n:cm:skip")
async def comment_skip(callback: CallbackQuery, state: FSMContext) -> None:
    if await need(callback, state, "class_id") is None:
        return
    await callback.answer()
    await state.update_data(comment=None)
    await show_nsd_preview(callback, state)


@router.callback_query(F.data.startswith("adm:n:ok:"))
async def save(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await need(callback, state, "reason", "date_from", "date_to",
                      "class_id")
    if data is None:
        return
    notify = callback.data.endswith(":1")
    await state.clear()

    async with session() as db:
        cur = await db.execute(
            "INSERT INTO non_school_days (date_from, date_to, class_id, "
            "reason, comment, announced, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (data["date_from"], data["date_to"], data["class_id"],
             data["reason"], data.get("comment"), 1 if notify else 0,
             callback.from_user.id, now_str()))
        nsd_id = cur.lastrowid
        await log_action(
            db, callback.from_user.id, "nsd_added",
            f"{fmt_range(data['date_from'], data['date_to'])} "
            f"{data['reason']}")
        await db.commit()
        recipients = await nsd_recipients(db, data["class_id"])

    note = "✅ Неучебный день сохранён."
    if notify:
        sent = await notify_non_school(bot, nsd_id, recipients)
        note += f"\n📨 Уведомлено: {sent} из {len(recipients)}."
    await callback.answer("Сохранено")
    await show_nsd_list(callback, note)


@router.callback_query(F.data.startswith("adm:n:"))
async def stale_nsd_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Кнопка устарела. Откройте раздел заново: /admin", show_alert=True)
