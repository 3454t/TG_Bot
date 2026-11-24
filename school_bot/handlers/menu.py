import html
import logging
from datetime import date, timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.repo import get_teacher, get_teachers, get_user, session
from handlers.common import edit_or_send, send_long
from keyboards.user import (back_menu_kb, main_menu_kb, school_days_kb,
                            school_nav_kb, teacher_actions_kb, teachers_kb)
from services.schedule import (build_school_pages, next_school_days,
                               render_teacher_day, render_user_day,
                               today_msk)

logger = logging.getLogger(__name__)
router = Router()


class DateInput(StatesGroup):
    waiting = State()


def parse_date(text: str, today: date) -> date | None:
    cleaned = text.strip().replace("/", ".").replace("-", ".")
    cleaned = cleaned.replace(" ", ".")
    parts = [p for p in cleaned.split(".") if p]
    try:
        if len(parts) == 2:
            day, month = int(parts[0]), int(parts[1])
            year = today.year
        elif len(parts) == 3:
            day, month, year = (int(p) for p in parts)
            if year < 100:
                year += 2000
        else:
            return None
        result = date(year, month, day)
    except ValueError:
        return None
    if abs((result - today).days) > 400:
        return None
    return result


def week_dates(today: date) -> list[date]:
    monday = today - timedelta(days=today.isoweekday() - 1)
    if today.isoweekday() > 5:
        monday += timedelta(days=7)
    return [monday + timedelta(days=i) for i in range(5)]


async def ensure_user(callback: CallbackQuery) -> bool:
    async with session() as db:
        user = await get_user(db, callback.from_user.id)
    if user is None:
        await callback.answer(
            "Сначала зарегистрируйтесь: нажмите /start", show_alert=True)
        return False
    return True


# ---------- Главное меню ----------

@router.callback_query(F.data == "m:menu")
async def open_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await edit_or_send(callback, "Главное меню:", main_menu_kb())


# ---------- Сегодня, завтра, неделя ----------

@router.callback_query(F.data.in_({"m:today", "m:tomorrow"}))
async def show_day(callback: CallbackQuery) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    day = today_msk()
    if callback.data == "m:tomorrow":
        day += timedelta(days=1)
    async with session() as db:
        text, _ = await render_user_day(db, callback.from_user.id, day)
    await send_long(callback.message, text, main_menu_kb())


@router.callback_query(F.data == "m:week")
async def show_week(callback: CallbackQuery) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    texts = []
    async with session() as db:
        for day in week_dates(today_msk()):
            text, _ = await render_user_day(db, callback.from_user.id, day)
            texts.append(text)
    await send_long(callback.message, "\n\n".join(texts), main_menu_kb())


# ---------- Выбор даты ----------

@router.callback_query(F.data == "m:date")
async def ask_date(callback: CallbackQuery, state: FSMContext) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    await state.set_state(DateInput.waiting)
    await edit_or_send(
        callback,
        "🔎 Введите дату в формате ДД.ММ или ДД.ММ.ГГГГ, например 02.12",
        back_menu_kb(),
    )


@router.message(DateInput.waiting, F.text)
async def receive_date(message: Message, state: FSMContext) -> None:
    day = parse_date(message.text, today_msk())
    if day is None:
        await message.answer(
            "Не получилось распознать дату. Введите её, например, "
            "так: 02.12 или 02.12.2026.")
        return
    await state.clear()
    async with session() as db:
        text, _ = await render_user_day(db, message.from_user.id, day)
    await send_long(message, text, main_menu_kb())


# ---------- Замены ----------

@router.callback_query(F.data == "m:subs")
async def show_substitutions(callback: CallbackQuery) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    today = today_msk()
    blocks = []
    async with session() as db:
        for offset in range(7):
            day = today + timedelta(days=offset)
            text, changed = await render_user_day(
                db, callback.from_user.id, day, only_changes=True)
            if text and changed:
                blocks.append(text)
    if blocks:
        text = ("⚠️ <b>Замены на ближайшие дни</b>\n\n"
                + "\n\n".join(blocks))
    else:
        text = "✅ На ближайшие 7 дней замен нет."
    await send_long(callback.message, text, main_menu_kb())


# ---------- Расписание учителя ----------

@router.callback_query(F.data == "m:teacher")
async def teacher_list(callback: CallbackQuery) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    async with session() as db:
        teachers = await get_teachers(db)
    await edit_or_send(
        callback, "Выберите учителя:",
        teachers_kb(teachers, "tv", "⬅️ В меню", "m:menu"))


@router.callback_query(F.data.startswith("tv:"))
async def teacher_chosen(callback: CallbackQuery) -> None:
    teacher_id = int(callback.data.split(":", 1)[1])
    async with session() as db:
        teacher = await get_teacher(db, teacher_id)
    if teacher is None:
        await callback.answer("Учитель не найден", show_alert=True)
        return
    await callback.answer()
    await edit_or_send(
        callback,
        f"🧑‍🏫 <b>{html.escape(teacher['full_name'])}</b>\nВыберите день:",
        teacher_actions_kb(teacher_id),
    )


@router.callback_query(F.data.startswith("td:"))
async def teacher_schedule(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit():
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    teacher_id = int(parts[1])
    kind = parts[2]
    today = today_msk()
    if kind == "today":
        days = [today]
    elif kind == "tomorrow":
        days = [today + timedelta(days=1)]
    else:
        days = week_dates(today)

    async with session() as db:
        teacher = await get_teacher(db, teacher_id)
        if teacher is None:
            await callback.answer("Учитель не найден", show_alert=True)
            return
        texts = [await render_teacher_day(db, teacher_id, d) for d in days]
    await callback.answer()
    header = f"🧑‍🏫 <b>{html.escape(teacher['full_name'])}</b>"
    await send_long(
        callback.message, header + "\n\n" + "\n\n".join(texts),
        teacher_actions_kb(teacher_id))


# ---------- Вся школа ----------

@router.callback_query(F.data == "m:school")
async def school_menu(callback: CallbackQuery) -> None:
    if not await ensure_user(callback):
        return
    await callback.answer()
    today = today_msk()
    await edit_or_send(
        callback, "🏫 Выберите день:",
        school_days_kb(next_school_days(today, 5), today))


@router.callback_query(F.data.startswith("sd:"))
async def school_page(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    try:
        day = date.fromisoformat(parts[1])
    except ValueError:
        await callback.answer("Некорректная дата", show_alert=True)
        return
    async with session() as db:
        pages = await build_school_pages(db, day)
    page = max(0, min(int(parts[2]), len(pages) - 1))
    text = pages[page] + f"\n\n<i>Страница {page + 1} из {len(pages)}</i>"
    await callback.answer()
    await edit_or_send(
        callback, text, school_nav_kb(parts[1], page, len(pages)))
