import html
import logging
from collections import Counter
from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.repo import (get_class, get_class_dimensions, get_classes,
                           get_teacher, get_teachers, log_action, session)
from handlers.admin_common import IsAdmin
from handlers.common import edit_or_send
from handlers.menu import parse_date
from keyboards.admin import (after_save_kb, cancel_kb, class_pick_kb,
                             date_pick_kb, groups_kb, kind_kb,
                             lesson_pick_kb, numbers_kb, preview_kb,
                             skip_kb, subject_pick_kb, teacher_pick_kb)
from services.notifications import notify_substitution
from services.recipients import sub_recipients
from services.schedule import (_apply_sub, _describe, _item_from_lesson,
                               _item_from_sub_added, format_item, get_bells,
                               get_non_school, load_lessons,
                               load_substitutions, next_school_days,
                               today_msk)
from services.substitutions import (create_substitution,
                                    get_or_create_subject)

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

WEEKDAY_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница",
                "суббота", "воскресенье"]

STEPS = {
    "cancel": ["comment"],
    "change": ["teacher", "subject", "room", "comment"],
    "self_study": ["teacher", "comment"],
    "move": ["moveto", "comment"],
    "add": ["lessonno", "subject", "teacher", "room", "groups", "comment"],
}


class SubWiz(StatesGroup):
    flow = State()
    text = State()


def fmt_date(d: date) -> str:
    return f"{d:%d.%m.%Y} ({WEEKDAY_FULL[d.isoweekday() - 1]})"


async def need(callback: CallbackQuery, state: FSMContext, *keys):
    data = await state.get_data()
    if any(k not in data for k in keys):
        await callback.answer(
            "Сессия устарела. Начните заново: /admin", show_alert=True)
        return None
    return data


async def expect(callback: CallbackQuery, state: FSMContext, step: str):
    data = await state.get_data()
    steps = data.get("steps") or []
    if not steps or steps[0] != step:
        await callback.answer("Кнопка устарела", show_alert=True)
        return None
    return data


# ---------- Записи, предпросмотр, получатели ----------

def make_records(data: dict, lesson) -> list[dict]:
    kind = data["kind"]
    comment = data.get("comment")
    if kind == "add":
        return [{
            "kind": "add", "lesson_no": data["new_lesson_no"],
            "base_lesson_id": None,
            "teacher_id": data["new_teacher_id"],
            "teacher_name": data["teacher_name"],
            "subject_id": data["subject_id"],
            "subject_name": data["subject_name"],
            "room": data["room"], "comment": comment,
            "groups": list(data["groups"]),
        }]
    base = {"base_lesson_id": lesson["id"], "lesson_no": lesson["lesson_no"],
            "groups": []}
    empty = {"teacher_id": None, "teacher_name": None, "subject_id": None,
             "subject_name": None, "room": None}
    if kind == "cancel":
        return [{**base, **empty, "kind": "cancel", "comment": comment}]
    if kind in ("change", "self_study"):
        rec = {**base, "kind": kind, "comment": comment,
               "teacher_id": data["new_teacher_id"],
               "teacher_name": data["teacher_name"],
               "subject_id": data["subject_id"],
               "subject_name": data["subject_name"],
               "room": data["room"]}
        return [rec]
    # перенос: отмена на старом месте + добавленный урок на новом
    target = data["move_to"]
    tail = f". {comment}" if comment else ""
    return [
        {**base, **empty, "kind": "cancel",
         "comment": f"Перенесён на {target} урок{tail}"},
        {"kind": "add", "lesson_no": target, "base_lesson_id": None,
         "teacher_id": lesson["teacher_id"],
         "teacher_name": lesson["teacher"],
         "subject_id": lesson["subject_id"],
         "subject_name": lesson["subject"],
         "room": lesson["room"],
         "comment": f"Перенесён с {lesson['lesson_no']} урока{tail}",
         "groups": sorted(lesson["groups"])},
    ]


def record_item(rec: dict, lesson, class_name: str, bells: dict) -> dict:
    sub = {
        "kind": rec["kind"], "new_teacher": rec["teacher_name"],
        "new_subject": rec["subject_name"], "new_room": rec["room"],
        "comment": rec["comment"], "lesson_no": rec["lesson_no"],
        "class_name": class_name, "groups": set(rec["groups"]),
    }
    if rec["base_lesson_id"] is None:
        return _item_from_sub_added(sub, bells)
    return _apply_sub(_item_from_lesson(lesson, bells), sub)


async def compute_recipients(db, data: dict, lesson, records: list[dict],
                             d: date) -> dict[int, str]:
    teacher_ids = set()
    if lesson and lesson["teacher_id"]:
        teacher_ids.add(lesson["teacher_id"])
    for rec in records:
        if rec["teacher_id"]:
            teacher_ids.add(rec["teacher_id"])
    group_ids = set(records[0]["groups"]) if lesson is None else set()
    return await sub_recipients(
        db, class_id=data["class_id"], d=d, base_lesson=lesson,
        group_ids=group_ids, teacher_ids=teacher_ids)


async def load_base_lesson(db, data: dict):
    if not data.get("lesson_id"):
        return None
    found = await load_lessons(db, lesson_ids=[data["lesson_id"]])
    return found[0] if found else None


async def show_preview(target, state: FSMContext) -> None:
    data = await state.get_data()
    kind = data["kind"]
    if kind == "change" and not (data["new_teacher_id"]
                                 or data["subject_name"] or data["room"]):
        await state.update_data(
            new_teacher_id=None, teacher_name=None, subject_id=None,
            subject_name=None, room=None, comment=None, steps=[])
        await edit_or_send(
            target,
            "Вы ничего не изменили (ни учителя, ни предмет, ни кабинет). "
            "Выберите тип замены ещё раз:", kind_kb())
        return

    d = date.fromisoformat(data["date"])
    async with session() as db:
        bells = await get_bells(db)
        lesson = await load_base_lesson(db, data)
        if data.get("lesson_id") and lesson is None:
            await edit_or_send(
                target, "Урок не найден. Начните заново: /admin")
            return
        records = make_records(data, lesson)
        items = [record_item(r, lesson, data["class_name"], bells)
                 for r in records]
        recipients = await compute_recipients(db, data, lesson, records, d)
        ns = await get_non_school(db, d, data["class_id"])

    lines = [
        "📝 <b>Проверьте замену</b>",
        f"Дата: <b>{fmt_date(d)}</b>",
        f"Класс: <b>{html.escape(data['class_name'])}</b>",
        "",
        "Так увидят пользователи:",
    ]
    lines += [format_item(item) for item in items]
    if ns:
        lines.append(
            "\n⚠️ На эту дату для класса отмечен неучебный день: "
            f"{html.escape(ns['reason'])}")
    roles = Counter(recipients.values())
    lines.append(
        f"\n👥 Получатели: <b>{len(recipients)}</b> "
        f"(ученики {roles.get('student', 0)}, "
        f"родители {roles.get('parent', 0)}, "
        f"учителя {roles.get('teacher', 0)})")
    await edit_or_send(target, "\n".join(lines), preview_kb())


# ---------- Шаги мастера ----------

async def ask_step(target, state: FSMContext) -> None:
    data = await state.get_data()
    steps = data.get("steps") or []
    if not steps:
        await state.set_state(SubWiz.flow)
        await show_preview(target, state)
        return
    step = steps[0]
    kind = data["kind"]

    if step == "teacher":
        async with session() as db:
            teachers = await get_teachers(db)
        await state.set_state(SubWiz.flow)
        if kind == "change":
            text = ("🧑‍🏫 Новый учитель? Если учитель не меняется, "
                    "нажмите «Пропустить».")
        else:
            text = "🧑‍🏫 Какой учитель будет на уроке? Можно пропустить."
        await edit_or_send(target, text, teacher_pick_kb(teachers, True))

    elif step == "subject":
        async with session() as db:
            cur = await db.execute(
                "SELECT id, name FROM subjects ORDER BY name")
            subjects = await cur.fetchall()
        await state.set_state(SubWiz.flow)
        if kind == "add":
            text = "📚 Выберите предмет нового урока:"
        else:
            text = ("📚 Новый предмет? Если предмет не меняется, "
                    "нажмите «Пропустить».")
        await edit_or_send(
            target, text, subject_pick_kb(subjects, kind != "add"))

    elif step == "room":
        await state.set_state(SubWiz.text)
        await state.update_data(awaiting="room")
        await edit_or_send(
            target,
            "🚪 Введите номер кабинета (например 25) или нажмите «Пропустить».",
            skip_kb("adm:w:r:skip", "⏭ Пропустить"))

    elif step == "comment":
        await state.set_state(SubWiz.text)
        await state.update_data(awaiting="comment")
        await edit_or_send(
            target,
            "💬 Введите комментарий к замене (до 300 символов) "
            "или нажмите «Без комментария».",
            skip_kb("adm:w:m:skip", "Без комментария"))

    elif step in ("moveto", "lessonno"):
        async with session() as db:
            bells = await get_bells(db)
        numbers = sorted(bells) or list(range(1, 8))
        if step == "moveto":
            numbers = [n for n in numbers if n != data.get("lesson_no")]
            text = "📅 На какой урок перенести?"
        else:
            text = "🔢 Какой номер у нового урока?"
        await state.set_state(SubWiz.flow)
        await edit_or_send(target, text, numbers_kb(numbers))

    elif step == "groups":
        async with session() as db:
            dims = await get_class_dimensions(db, data["class_id"])
        options = [[g["id"], g["title"]] for dim in dims
                   for g in dim["groups"]]
        if not options:
            await advance(target, state)
            return
        await state.set_state(SubWiz.flow)
        await state.update_data(group_options=options, groups=[])
        await edit_or_send(
            target,
            "👥 Для каких групп этот урок? Отметьте нужные и нажмите "
            "«Готово». Если ничего не отмечено, урок увидит весь класс.",
            groups_kb(options, set()))


async def advance(target, state: FSMContext, **updates) -> None:
    data = await state.get_data()
    steps = list(data.get("steps") or [])[1:]
    await state.set_state(SubWiz.flow)
    await state.update_data(steps=steps, **updates)
    await ask_step(target, state)


# ---------- Дата и класс ----------

async def show_dates(target) -> None:
    dates = next_school_days(today_msk(), 5)
    await edit_or_send(
        target, "➕ <b>Новая замена</b>\nНа какую дату?", date_pick_kb(dates))


async def show_class_pick(target, state: FSMContext) -> None:
    data = await state.get_data()
    d = date.fromisoformat(data["date"])
    async with session() as db:
        classes = await get_classes(db)
    text = f"Дата: <b>{fmt_date(d)}</b>\n"
    if d.isoweekday() > 5:
        text += "⚠️ Это выходной день.\n"
    text += "Выберите класс:"
    await edit_or_send(target, text, class_pick_kb(classes))


@router.callback_query(F.data == "adm:sub")
async def start_wizard(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SubWiz.flow)
    await state.set_data({})
    await callback.answer()
    await show_dates(callback)


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:d:"))
async def date_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        d = date.fromisoformat(callback.data.split(":", 3)[3])
    except ValueError:
        await callback.answer("Некорректная дата", show_alert=True)
        return
    await callback.answer()
    await state.update_data(date=d.isoformat())
    await show_class_pick(callback, state)


@router.callback_query(SubWiz.flow, F.data == "adm:w:dx")
async def ask_custom_date(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(SubWiz.text)
    await state.update_data(awaiting="date")
    await edit_or_send(
        callback, "Введите дату: ДД.ММ или ДД.ММ.ГГГГ, например 02.12",
        cancel_kb("adm:menu"))


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:c:"))
async def class_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    data = await need(callback, state, "date")
    if data is None:
        return
    class_id = int(callback.data.split(":")[3])
    d = date.fromisoformat(data["date"])
    async with session() as db:
        cls = await get_class(db, class_id)
        lessons = await load_lessons(
            db, class_id=class_id, weekday=d.isoweekday())
        subs = await load_substitutions(db, d)
    if cls is None:
        await callback.answer("Класс не найден", show_alert=True)
        return
    marked = {s["base_lesson_id"] for s in subs
              if s["class_id"] == class_id and s["base_lesson_id"]}
    await state.update_data(
        class_id=cls["id"], class_name=cls["name"], lesson_id=None,
        lesson_no=None, kind=None, steps=[], new_teacher_id=None,
        teacher_name=None, subject_id=None, subject_name=None, room=None,
        comment=None, groups=[], move_to=None, new_lesson_no=None)
    await callback.answer()
    await edit_or_send(
        callback,
        f"Дата: <b>{fmt_date(d)}</b>\nКласс: <b>{html.escape(cls['name'])}</b>\n"
        "Выберите урок (⚠️ — на урок уже есть замена):",
        lesson_pick_kb(lessons, marked))


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:l:"))
async def lesson_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    data = await need(callback, state, "class_id")
    if data is None:
        return
    arg = callback.data.split(":")[3]
    if arg == "new":
        await state.update_data(
            kind="add", lesson_id=None, steps=list(STEPS["add"]))
        await callback.answer()
        await ask_step(callback, state)
        return

    lesson_id = int(arg)
    d = date.fromisoformat(data["date"])
    async with session() as db:
        lessons = await load_lessons(db, lesson_ids=[lesson_id])
        subs = await load_substitutions(db, d)
    if not lessons or lessons[0]["class_id"] != data["class_id"]:
        await callback.answer("Урок не найден", show_alert=True)
        return
    if any(s["base_lesson_id"] == lesson_id for s in subs):
        await callback.answer(
            "На этот урок уже есть замена. Изменить или удалить её можно "
            "в разделе «Замены на дату».", show_alert=True)
        return
    lesson = lessons[0]
    await state.update_data(
        lesson_id=lesson_id, lesson_no=lesson["lesson_no"])
    await callback.answer()
    await edit_or_send(
        callback,
        f"Урок {lesson['lesson_no']}: "
        f"{html.escape(_describe(_item_from_lesson(lesson, {})))}\n"
        "Что сделать?", kind_kb())


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:k:"))
async def kind_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    data = await need(callback, state, "lesson_id", "class_id")
    if data is None:
        return
    kind = callback.data.split(":")[3]
    if kind not in ("cancel", "change", "self_study", "move") \
            or not data["lesson_id"]:
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    await state.update_data(kind=kind, steps=list(STEPS[kind]))
    await callback.answer()
    await ask_step(callback, state)


# ---------- Ответы на шаги ----------

@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:t:"))
async def teacher_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect(callback, state, "teacher") is None:
        return
    arg = callback.data.split(":")[3]
    updates = {}
    if arg != "skip":
        async with session() as db:
            teacher = await get_teacher(db, int(arg))
        if teacher is None:
            await callback.answer("Учитель не найден", show_alert=True)
            return
        updates = {"new_teacher_id": teacher["id"],
                   "teacher_name": teacher["full_name"]}
    await callback.answer()
    await advance(callback, state, **updates)


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:s:"))
async def subject_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect(callback, state, "subject") is None:
        return
    arg = callback.data.split(":")[3]
    if arg == "new":
        await callback.answer()
        await state.set_state(SubWiz.text)
        await state.update_data(awaiting="subject")
        await edit_or_send(
            callback, "✏️ Введите название предмета:", cancel_kb("adm:menu"))
        return
    updates = {}
    if arg != "skip":
        async with session() as db:
            cur = await db.execute(
                "SELECT id, name FROM subjects WHERE id = ?", (int(arg),))
            row = await cur.fetchone()
        if row is None:
            await callback.answer("Предмет не найден", show_alert=True)
            return
        updates = {"subject_id": row["id"], "subject_name": row["name"]}
    await callback.answer()
    await advance(callback, state, **updates)


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:n:"))
async def number_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    steps = data.get("steps") or []
    if not steps or steps[0] not in ("moveto", "lessonno"):
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    number = int(callback.data.split(":")[3])
    key = "move_to" if steps[0] == "moveto" else "new_lesson_no"
    await callback.answer()
    await advance(callback, state, **{key: number})


@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:g:"))
async def group_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    data = await expect(callback, state, "groups")
    if data is None:
        return
    arg = callback.data.split(":")[3]
    if arg == "done":
        await callback.answer()
        await advance(callback, state)
        return
    group_id = int(arg)
    options = data["group_options"]
    if group_id not in {o[0] for o in options}:
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    selected = list(data["groups"])
    if group_id in selected:
        selected.remove(group_id)
    else:
        selected.append(group_id)
    await state.update_data(groups=selected)
    await callback.answer()
    await edit_or_send(
        callback,
        "👥 Для каких групп этот урок? Отметьте нужные и нажмите «Готово». "
        "Если ничего не отмечено, урок увидит весь класс.",
        groups_kb(options, set(selected)))


@router.callback_query(SubWiz.text, F.data == "adm:w:r:skip")
async def room_skip(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect(callback, state, "room") is None:
        return
    await callback.answer()
    await advance(callback, state, room=None, awaiting=None)


@router.callback_query(SubWiz.text, F.data == "adm:w:m:skip")
async def comment_skip(callback: CallbackQuery, state: FSMContext) -> None:
    if await expect(callback, state, "comment") is None:
        return
    await callback.answer()
    await advance(callback, state, comment=None, awaiting=None)


@router.message(SubWiz.text, F.text)
async def receive_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    awaiting = data.get("awaiting")
    text = message.text.strip()

    if awaiting == "date":
        d = parse_date(text, today_msk())
        if d is None:
            await message.answer(
                "Не получилось распознать дату. Введите её, например, "
                "так: 02.12 или 02.12.2026.")
            return
        await state.set_state(SubWiz.flow)
        await state.update_data(date=d.isoformat(), awaiting=None)
        await show_class_pick(message, state)

    elif awaiting == "room":
        await advance(message, state, room=text[:20], awaiting=None)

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
        await advance(
            message, state,
            subject_id=row["id"] if row else None,
            subject_name=row["name"] if row else name, awaiting=None)

    elif awaiting == "comment":
        await advance(message, state, comment=text[:300], awaiting=None)

    else:
        await message.answer("Сессия устарела. Начните заново: /admin")
        await state.clear()


# ---------- Сохранение ----------

@router.callback_query(SubWiz.flow, F.data.startswith("adm:w:ok:"))
async def save_substitution(callback: CallbackQuery, state: FSMContext,
                            bot: Bot) -> None:
    data = await need(callback, state, "kind", "class_id", "date")
    if data is None or not data["kind"]:
        return
    notify = callback.data.endswith(":1")
    d = date.fromisoformat(data["date"])
    await state.clear()

    async with session() as db:
        lesson = await load_base_lesson(db, data)
        if data.get("lesson_id"):
            if lesson is None:
                await callback.answer("Урок не найден", show_alert=True)
                return
            existing = await load_substitutions(db, d)
            if any(s["base_lesson_id"] == lesson["id"] for s in existing):
                await callback.answer(
                    "На этот урок уже есть замена", show_alert=True)
                return
        records = make_records(data, lesson)
        sub_ids = []
        for rec in records:
            subject_id = rec["subject_id"]
            if subject_id is None and rec["subject_name"]:
                subject_id = await get_or_create_subject(
                    db, rec["subject_name"])
            sub_ids.append(await create_substitution(
                db, d=d, class_id=data["class_id"],
                lesson_no=rec["lesson_no"],
                base_lesson_id=rec["base_lesson_id"], kind=rec["kind"],
                new_teacher_id=rec["teacher_id"], new_subject_id=subject_id,
                new_room=rec["room"], comment=rec["comment"],
                group_ids=rec["groups"], created_by=callback.from_user.id))
        await log_action(
            db, callback.from_user.id, "sub_added",
            f"{d:%d.%m.%Y} {data['class_name']} урок "
            f"{records[0]['lesson_no']} ({data['kind']})")
        await db.commit()
        recipients = await compute_recipients(db, data, lesson, records, d)

    await callback.answer("Замена сохранена")
    text = (f"✅ Замена сохранена: {fmt_date(d)}, "
            f"{html.escape(data['class_name'])}.")
    if notify:
        sent = await notify_substitution(bot, sub_ids, recipients)
        text += f"\n📨 Уведомлено: {sent} из {len(recipients)}."
    else:
        text += "\nУведомления не отправлялись."
    await edit_or_send(callback, text, after_save_kb())


@router.callback_query(F.data.startswith("adm:w:"))
async def stale_wizard_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Кнопка устарела. Начните заново: /admin", show_alert=True)
