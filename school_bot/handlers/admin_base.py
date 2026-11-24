import html
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.repo import (get_class, get_class_dimensions, get_classes,
                           get_teacher, get_teachers, log_action, session)
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send
from keyboards.admin import cancel_kb, skip_kb
from services.schedule import (_describe, _item_from_lesson, get_bells,
                               load_lessons)
from services.substitutions import get_or_create_subject

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

WD_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт"]
WD_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница"]
ADD_STEPS = ["lessonno", "subject", "teacher", "room", "groups"]
EDITABLE = {"teacher_id", "subject_id", "room", "lesson_no"}


class BaseEdit(StatesGroup):
    text = State()


class BaseAdd(StatesGroup):
    flow = State()
    text = State()


def make_kb(buttons, per_row: int = 1, extra=()):
    b = InlineKeyboardBuilder()
    for text, data in buttons:
        b.button(text=text, callback_data=data)
    for text, data in extra:
        b.button(text=text, callback_data=data)
    count = len(buttons)
    sizes = [per_row] * (count // per_row)
    if count % per_row:
        sizes.append(count % per_row)
    sizes += [1] * len(extra)
    b.adjust(*sizes)
    return b.as_markup()


async def get_lesson(db, lesson_id: int):
    found = await load_lessons(db, lesson_ids=[lesson_id])
    return found[0] if found else None


def lesson_label(l: dict) -> str:
    label = f"{l['lesson_no']}. {l['subject']}"
    if l["group_codes"]:
        label += f" [{l['group_codes']}]"
    if l["teacher"]:
        label += f" — {l['teacher']}"
    return label


async def update_lesson(db, lesson: dict, column: str, value,
                        admin_id: int) -> None:
    if column not in EDITABLE:
        raise ValueError(column)
    await db.execute(
        f"UPDATE lessons SET {column} = ? WHERE id = ?", (value, lesson["id"]))
    await log_action(
        db, admin_id, "lesson_edited",
        f"{lesson['class_name']} {WD_SHORT[lesson['weekday'] - 1]} "
        f"урок {lesson['lesson_no']}: {column}")
    await db.commit()


# ---------- Класс, день, список уроков ----------

@router.callback_query(F.data == "adm:base")
async def open_base(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    async with session() as db:
        classes = await get_classes(db)
    await edit_or_send(
        callback,
        "✏️ <b>Правка базового расписания</b>\n"
        "⚠️ Изменения действуют на все недели вперёд. Для разовых "
        "изменений используйте замены.\n\nВыберите класс:",
        make_kb([(c["name"], f"adm:b:c:{c['id']}") for c in classes], 4,
                [("⬅️ В админ-панель", "adm:menu")]))


@router.callback_query(F.data.regexp(r"^adm:b:c:\d+$"))
async def pick_weekday(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    class_id = int(callback.data.split(":")[3])
    async with session() as db:
        cls = await get_class(db, class_id)
    if cls is None:
        await callback.answer("Класс не найден", show_alert=True)
        return
    await callback.answer()
    await edit_or_send(
        callback, f"Класс <b>{html.escape(cls['name'])}</b>. Выберите день:",
        make_kb([(WD_SHORT[i], f"adm:b:w:{class_id}:{i + 1}")
                 for i in range(5)], 5,
                [("⬅️ К списку классов", "adm:base")]))


async def show_day(target, class_id: int, weekday: int,
                   note: str = "") -> None:
    async with session() as db:
        cls = await get_class(db, class_id)
        lessons = await load_lessons(db, class_id=class_id, weekday=weekday)
    if cls is None:
        await edit_or_send(target, "Класс не найден.")
        return
    text = (f"Класс <b>{html.escape(cls['name'])}</b>, "
            f"{WD_FULL[weekday - 1]}. Выберите урок:")
    if not lessons:
        text = (f"Класс <b>{html.escape(cls['name'])}</b>, "
                f"{WD_FULL[weekday - 1]}: уроков нет.")
    if note:
        text = f"{note}\n\n{text}"
    await edit_or_send(
        target, text,
        make_kb([(lesson_label(l), f"adm:b:v:{l['id']}") for l in lessons], 1,
                [("➕ Добавить урок", f"adm:b:add:{class_id}:{weekday}"),
                 ("⬅️ К дням недели", f"adm:b:c:{class_id}")]))


@router.callback_query(F.data.regexp(r"^adm:b:w:\d+:\d+$"))
async def open_day(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = callback.data.split(":")
    weekday = int(parts[4])
    if not 1 <= weekday <= 5:
        await callback.answer("Некорректный день", show_alert=True)
        return
    await callback.answer()
    await show_day(callback, int(parts[3]), weekday)


# ---------- Карточка урока ----------

async def show_lesson(target, lesson_id: int, note: str = "") -> None:
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await edit_or_send(target, "Урок не найден (возможно, удалён).")
            return
        cur = await db.execute(
            "SELECT COUNT(*) AS n FROM substitutions "
            "WHERE base_lesson_id = ? AND status = 'active'", (lesson_id,))
        subs_count = (await cur.fetchone())["n"]

    lines = [
        f"✏️ <b>Урок {lesson['lesson_no']}</b>, "
        f"{WD_FULL[lesson['weekday'] - 1]}, "
        f"класс {html.escape(lesson['class_name'])}",
        html.escape(_describe(_item_from_lesson(lesson, {}))),
        "Группы: " + (lesson["group_codes"] or "весь класс"),
        f"Активных замен на этот урок: {subs_count}",
    ]
    if note:
        lines.insert(0, note + "\n")
    cid, wd = lesson["class_id"], lesson["weekday"]
    await edit_or_send(
        target, "\n".join(lines),
        make_kb([("🧑‍🏫 Учитель", f"adm:b:et:{lesson_id}"),
                 ("📚 Предмет", f"adm:b:es:{lesson_id}"),
                 ("🚪 Кабинет", f"adm:b:er:{lesson_id}"),
                 ("🔢 Номер урока", f"adm:b:en:{lesson_id}")], 2,
                [("🗑 Удалить урок", f"adm:b:dl:{lesson_id}"),
                 ("⬅️ К урокам дня", f"adm:b:w:{cid}:{wd}")]))


@router.callback_query(F.data.regexp(r"^adm:b:v:\d+$"))
async def open_lesson(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await show_lesson(callback, int(callback.data.split(":")[3]))


# ---------- Правка полей ----------

@router.callback_query(F.data.regexp(r"^adm:b:et:\d+$"))
async def edit_teacher(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    lesson_id = int(callback.data.split(":")[3])
    async with session() as db:
        teachers = await get_teachers(db)
    await callback.answer()
    await edit_or_send(
        callback, "🧑‍🏫 Выберите учителя:",
        make_kb([(t["full_name"], f"adm:b:tp:{lesson_id}:{t['id']}")
                 for t in teachers], 2,
                [("🚫 Без учителя", f"adm:b:tp:{lesson_id}:0"),
                 ("Отмена", f"adm:b:v:{lesson_id}")]))


@router.callback_query(F.data.regexp(r"^adm:b:tp:\d+:\d+$"))
async def apply_teacher(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    lesson_id, teacher_id = int(parts[3]), int(parts[4])
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await callback.answer("Урок не найден", show_alert=True)
            return
        if teacher_id and await get_teacher(db, teacher_id) is None:
            await callback.answer("Учитель не найден", show_alert=True)
            return
        await update_lesson(
            db, lesson, "teacher_id", teacher_id or None,
            callback.from_user.id)
    await callback.answer("Изменено")
    await show_lesson(callback, lesson_id, "✅ Учитель изменён.")


@router.callback_query(F.data.regexp(r"^adm:b:es:\d+$"))
async def edit_subject(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    lesson_id = int(callback.data.split(":")[3])
    async with session() as db:
        cur = await db.execute("SELECT id, name FROM subjects ORDER BY name")
        subjects = await cur.fetchall()
    await callback.answer()
    await edit_or_send(
        callback, "📚 Выберите предмет:",
        make_kb([(s["name"], f"adm:b:sp:{lesson_id}:{s['id']}")
                 for s in subjects], 2,
                [("✏️ Ввести новое название", f"adm:b:sn:{lesson_id}"),
                 ("Отмена", f"adm:b:v:{lesson_id}")]))


@router.callback_query(F.data.regexp(r"^adm:b:sp:\d+:\d+$"))
async def apply_subject(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    lesson_id, subject_id = int(parts[3]), int(parts[4])
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        cur = await db.execute(
            "SELECT id FROM subjects WHERE id = ?", (subject_id,))
        exists = await cur.fetchone()
        if lesson is None or exists is None:
            await callback.answer("Не найдено", show_alert=True)
            return
        await update_lesson(
            db, lesson, "subject_id", subject_id, callback.from_user.id)
    await callback.answer("Изменено")
    await show_lesson(callback, lesson_id, "✅ Предмет изменён.")


@router.callback_query(F.data.regexp(r"^adm:b:(sn|er):\d+$"))
async def edit_text_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    field = "subject" if parts[2] == "sn" else "room"
    lesson_id = int(parts[3])
    await state.clear()
    await state.set_state(BaseEdit.text)
    await state.update_data(lesson_id=lesson_id, field=field)
    await callback.answer()
    if field == "subject":
        prompt = "✏️ Введите название предмета (до 60 символов):"
    else:
        prompt = ("🚪 Введите номер кабинета (до 20 символов) или «-», "
                  "чтобы убрать кабинет:")
    await edit_or_send(callback, prompt, cancel_kb(f"adm:b:v:{lesson_id}"))


@router.message(BaseEdit.text, F.text)
async def edit_text_receive(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    lesson_id, field = data.get("lesson_id"), data.get("field")
    text = message.text.strip()
    if lesson_id is None or field not in ("subject", "room"):
        await state.clear()
        await message.answer("Сессия устарела. Откройте /admin")
        return
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await state.clear()
            await message.answer("Урок не найден.")
            return
        if field == "room":
            await update_lesson(
                db, lesson, "room", None if text in ("-", "0") else text[:20],
                message.from_user.id)
        else:
            if len(text) < 2:
                await message.answer("Название слишком короткое.")
                return
            subject_id = await get_or_create_subject(db, text[:60])
            await update_lesson(
                db, lesson, "subject_id", subject_id, message.from_user.id)
    await state.clear()
    await show_lesson(message, lesson_id, "✅ Изменено.")


@router.callback_query(F.data.regexp(r"^adm:b:en:\d+$"))
async def edit_number(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    lesson_id = int(callback.data.split(":")[3])
    async with session() as db:
        bells = await get_bells(db)
    await callback.answer()
    await edit_or_send(
        callback, "🔢 Выберите новый номер урока:",
        make_kb([(str(n), f"adm:b:np:{lesson_id}:{n}")
                 for n in sorted(bells)], 4,
                [("Отмена", f"adm:b:v:{lesson_id}")]))


@router.callback_query(F.data.regexp(r"^adm:b:np:\d+:\d+$"))
async def apply_number(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    lesson_id, number = int(parts[3]), int(parts[4])
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await callback.answer("Урок не найден", show_alert=True)
            return
        await update_lesson(
            db, lesson, "lesson_no", number, callback.from_user.id)
    await callback.answer("Изменено")
    await show_lesson(callback, lesson_id, "✅ Номер урока изменён.")


# ---------- Удаление ----------

@router.callback_query(F.data.regexp(r"^adm:b:dl:\d+$"))
async def delete_ask(callback: CallbackQuery) -> None:
    lesson_id = int(callback.data.split(":")[3])
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await callback.answer("Урок не найден", show_alert=True)
            return
        cur = await db.execute(
            "SELECT COUNT(*) AS n FROM substitutions "
            "WHERE base_lesson_id = ?", (lesson_id,))
        subs_count = (await cur.fetchone())["n"]
    text = (f"Удалить урок {lesson['lesson_no']} "
            f"({html.escape(lesson['subject'])}) из расписания класса "
            f"{html.escape(lesson['class_name'])}?")
    if subs_count:
        text += (f"\n\n⚠️ Вместе с уроком будут удалены связанные замены: "
                 f"{subs_count}.")
    await callback.answer()
    await edit_or_send(
        callback, text,
        make_kb([("✅ Да, удалить", f"adm:b:dy:{lesson_id}"),
                 ("Отмена", f"adm:b:v:{lesson_id}")]))


@router.callback_query(F.data.regexp(r"^adm:b:dy:\d+$"))
async def delete_do(callback: CallbackQuery) -> None:
    lesson_id = int(callback.data.split(":")[3])
    async with session() as db:
        lesson = await get_lesson(db, lesson_id)
        if lesson is None:
            await callback.answer("Урок уже удалён", show_alert=True)
            return
        await db.execute(
            "DELETE FROM substitutions WHERE base_lesson_id = ?", (lesson_id,))
        await db.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
        await log_action(
            db, callback.from_user.id, "lesson_deleted",
            f"{lesson['class_name']} {WD_SHORT[lesson['weekday'] - 1]} "
            f"урок {lesson['lesson_no']} {lesson['subject']}")
        await db.commit()
    await callback.answer("Удалено")
    await show_day(callback, lesson["class_id"], lesson["weekday"],
                   "✅ Урок удалён.")


# ---------- Добавление урока ----------

@router.callback_query(F.data.regexp(r"^adm:b:add:\d+:\d+$"))
async def add_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    await state.clear()
    await state.set_state(BaseAdd.flow)
    await state.set_data({
        "class_id": int(parts[3]), "weekday": int(parts[4]),
        "steps": list(ADD_STEPS), "lesson_no": None, "subject_id": None,
        "subject_name": None, "teacher_id": None, "teacher_name": None,
        "room": None, "groups": [], "group_options": []})
    await callback.answer()
    await add_ask(callback, state)


async def add_advance(target, state: FSMContext, **updates) -> None:
    data = await state.get_data()
    steps = list(data.get("steps") or [])[1:]
    await state.set_state(BaseAdd.flow)
    await state.update_data(steps=steps, **updates)
    await add_ask(target, state)


async def add_ask(target, state: FSMContext) -> None:
    data = await state.get_data()
    steps = data.get("steps") or []
    back = f"adm:b:w:{data['class_id']}:{data['weekday']}"
    if not steps:
        await add_summary(target, state)
        return
    step = steps[0]

    if step == "lessonno":
        async with session() as db:
            bells = await get_bells(db)
        await edit_or_send(
            target, "➕ <b>Новый урок</b>\n🔢 Какой номер урока?",
            make_kb([(str(n), f"adm:b:an:{n}") for n in sorted(bells)], 4,
                    [("❌ Отмена", back)]))

    elif step == "subject":
        async with session() as db:
            cur = await db.execute(
                "SELECT id, name FROM subjects ORDER BY name")
            subjects = await cur.fetchall()
        await edit_or_send(
            target, "📚 Выберите предмет:",
            make_kb([(s["name"], f"adm:b:as:{s['id']}") for s in subjects], 2,
                    [("✏️ Ввести новое название", "adm:b:as:new"),
                     ("❌ Отмена", back)]))

    elif step == "teacher":
        async with session() as db:
            teachers = await get_teachers(db)
        await edit_or_send(
            target, "🧑‍🏫 Выберите учителя (можно пропустить):",
            make_kb([(t["full_name"], f"adm:b:at:{t['id']}")
                     for t in teachers], 2,
                    [("⏭ Пропустить", "adm:b:at:skip"), ("❌ Отмена", back)]))

    elif step == "room":
        await state.set_state(BaseAdd.text)
        await state.update_data(awaiting="room")
        await edit_or_send(
            target, "🚪 Введите номер кабинета или нажмите «Пропустить».",
            skip_kb("adm:b:ar:skip", "⏭ Пропустить"))

    elif step == "groups":
        async with session() as db:
            dims = await get_class_dimensions(db, data["class_id"])
        options = [[g["id"], g["title"]] for dim in dims
                   for g in dim["groups"]]
        if not options:
            await add_advance(target, state)
            return
        await state.update_data(group_options=options, groups=[])
        await edit_or_send(
            target,
            "👥 Для каких групп этот урок? Отметьте нужные и нажмите "
            "«Готово». Если ничего не отмечено, урок у всего класса.",
            groups_markup(options, set(), back))


def groups_markup(options, selected: set, back: str):
    buttons = [(("✅ " if gid in selected else "") + title,
                f"adm:b:ag:{gid}") for gid, title in options]
    return make_kb(buttons, 2,
                   [("➡️ Готово", "adm:b:ag:done"), ("❌ Отмена", back)])


async def expect_add(callback: CallbackQuery, state: FSMContext, step: str):
    data = await state.get_data()
    steps = data.get("steps") or []
    if not steps or steps[0] != step:
        await callback.answer("Кнопка устарела", show_alert=True)
        return None
    return data


@router.callback_query(BaseAdd.flow, F.data.startswith("adm:b:an:"))
async def add_number(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect_add(callback, state, "lessonno") is None:
        return
    await callback.answer()
    await add_advance(callback, state, lesson_no=int(callback.data.split(":")[3]))


@router.callback_query(BaseAdd.flow, F.data.startswith("adm:b:as:"))
async def add_subject(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect_add(callback, state, "subject") is None:
        return
    arg = callback.data.split(":")[3]
    if arg == "new":
        await callback.answer()
        await state.set_state(BaseAdd.text)
        await state.update_data(awaiting="subject")
        data = await state.get_data()
        await edit_or_send(
            callback, "✏️ Введите название предмета:",
            cancel_kb(f"adm:b:w:{data['class_id']}:{data['weekday']}"))
        return
    async with session() as db:
        cur = await db.execute(
            "SELECT id, name FROM subjects WHERE id = ?", (int(arg),))
        row = await cur.fetchone()
    if row is None:
        await callback.answer("Предмет не найден", show_alert=True)
        return
    await callback.answer()
    await add_advance(
        callback, state, subject_id=row["id"], subject_name=row["name"])


@router.callback_query(BaseAdd.flow, F.data.startswith("adm:b:at:"))
async def add_teacher(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect_add(callback, state, "teacher") is None:
        return
    arg = callback.data.split(":")[3]
    updates = {}
    if arg != "skip":
        async with session() as db:
            teacher = await get_teacher(db, int(arg))
        if teacher is None:
            await callback.answer("Учитель не найден", show_alert=True)
            return
        updates = {"teacher_id": teacher["id"],
                   "teacher_name": teacher["full_name"]}
    await callback.answer()
    await add_advance(callback, state, **updates)


@router.callback_query(BaseAdd.text, F.data == "adm:b:ar:skip")
async def add_room_skip(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect_add(callback, state, "room") is None:
        return
    await callback.answer()
    await add_advance(callback, state, room=None, awaiting=None)


@router.callback_query(BaseAdd.flow, F.data.startswith("adm:b:ag:"))
async def add_groups(callback: CallbackQuery, state: FSMContext) -> None:
    data = await expect_add(callback, state, "groups")
    if data is None:
        return
    arg = callback.data.split(":")[3]
    if arg == "done":
        await callback.answer()
        await add_advance(callback, state)
        return
    gid = int(arg)
    options = data["group_options"]
    if gid not in {o[0] for o in options}:
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    selected = list(data["groups"])
    if gid in selected:
        selected.remove(gid)
    else:
        selected.append(gid)
    await state.update_data(groups=selected)
    await callback.answer()
    await edit_or_send(
        callback,
        "👥 Для каких групп этот урок? Отметьте нужные и нажмите «Готово». "
        "Если ничего не отмечено, урок у всего класса.",
        groups_markup(options, set(selected),
                      f"adm:b:w:{data['class_id']}:{data['weekday']}"))


@router.message(BaseAdd.text, F.text)
async def add_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    awaiting = data.get("awaiting")
    text = message.text.strip()
    if awaiting == "room":
        await add_advance(message, state, room=text[:20], awaiting=None)
    elif awaiting == "subject":
        if len(text) < 2:
            await message.answer("Название слишком короткое. Введите ещё раз.")
            return
        name = text[:60]
        async with session() as db:
            cur = await db.execute(
                "SELECT id, name FROM subjects WHERE name = ? COLLATE NOCASE",
                (name,))
            row = await cur.fetchone()
        await add_advance(
            message, state, subject_id=row["id"] if row else None,
            subject_name=row["name"] if row else name, awaiting=None)
    else:
        await state.clear()
        await message.answer("Сессия устарела. Откройте /admin")


async def add_summary(target, state: FSMContext) -> None:
    data = await state.get_data()
    async with session() as db:
        cls = await get_class(db, data["class_id"])
        lessons = await load_lessons(
            db, class_id=data["class_id"], weekday=data["weekday"])
        group_titles = [o[1] for o in data["group_options"]
                        if o[0] in data["groups"]]
    same_time = [l for l in lessons if l["lesson_no"] == data["lesson_no"]]
    lines = [
        "📝 <b>Проверьте новый урок</b>",
        f"Класс: <b>{html.escape(cls['name'])}</b>, "
        f"{WD_FULL[data['weekday'] - 1]}",
        f"Номер урока: {data['lesson_no']}",
        f"Предмет: {html.escape(data['subject_name'])}",
        f"Учитель: {html.escape(data['teacher_name'] or '—')}",
        f"Кабинет: {html.escape(data['room'] or '—')}",
        "Группы: " + (", ".join(group_titles) or "весь класс"),
    ]
    if same_time and (not data["groups"]
                      or any(not l["groups"] for l in same_time)):
        lines.append(
            "\n⚠️ В это время у класса уже есть урок. Проверьте, что "
            "дублирования нет.")
    await state.set_state(BaseAdd.flow)
    await edit_or_send(
        target, "\n".join(lines),
        make_kb([("✅ Сохранить", "adm:b:ok"),
                 ("❌ Отмена",
                  f"adm:b:w:{data['class_id']}:{data['weekday']}")]))


@router.callback_query(BaseAdd.flow, F.data == "adm:b:ok")
async def add_save(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("steps") or data.get("lesson_no") is None \
            or not data.get("subject_name"):
        await callback.answer("Сессия устарела", show_alert=True)
        return
    await state.clear()
    async with session() as db:
        subject_id = data["subject_id"]
        if subject_id is None:
            subject_id = await get_or_create_subject(db, data["subject_name"])
        cur = await db.execute(
            "INSERT INTO lessons (weekday, lesson_no, class_id, subject_id, "
            "teacher_id, room, kind) VALUES (?, ?, ?, ?, ?, ?, 'normal')",
            (data["weekday"], data["lesson_no"], data["class_id"],
             subject_id, data["teacher_id"], data["room"]))
        lesson_id = cur.lastrowid
        for gid in data["groups"]:
            await db.execute(
                "INSERT OR IGNORE INTO lesson_groups (lesson_id, group_id) "
                "VALUES (?, ?)", (lesson_id, gid))
        await log_action(
            db, callback.from_user.id, "lesson_edited",
            f"добавлен урок {data['lesson_no']} {data['subject_name']} "
            f"(класс #{data['class_id']}, день {data['weekday']})")
        await db.commit()
    await callback.answer("Сохранено")
    await show_day(callback, data["class_id"], data["weekday"],
                   "✅ Урок добавлен.")


@router.callback_query(F.data.startswith("adm:b:"))
async def stale_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Кнопка устарела. Откройте раздел заново: /admin", show_alert=True)
