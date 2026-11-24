import html
from datetime import date, datetime, timedelta

from config import TIMEZONE
from database.repo import get_classes, get_subscriptions, get_teacher_link

DAY_FULL = {
    1: "Понедельник", 2: "Вторник", 3: "Среда", 4: "Четверг",
    5: "Пятница", 6: "Суббота", 7: "Воскресенье",
}
DAY_SHORT = {
    1: "Пн", 2: "Вт", 3: "Ср", 4: "Чт", 5: "Пт", 6: "Сб", 7: "Вс",
}


# ---------- Даты ----------

def today_msk() -> date:
    return datetime.now(TIMEZONE).date()


def next_school_days(start: date, count: int = 5) -> list[date]:
    """Ближайшие учебные дни (пн-пт), начиная со start включительно."""
    result: list[date] = []
    current = start
    while len(result) < count:
        if current.isoweekday() <= 5:
            result.append(current)
        current += timedelta(days=1)
    return result


# ---------- Загрузка данных ----------

async def get_bells(db) -> dict[int, str]:
    cur = await db.execute(
        "SELECT lesson_no, start_time, end_time FROM bell_schedule "
        "ORDER BY lesson_no")
    return {
        r["lesson_no"]: f"{r['start_time']}–{r['end_time']}"
        for r in await cur.fetchall()
    }


def _parse_ids(text) -> set[int]:
    return {int(x) for x in (text or "").split(",") if x}


async def load_lessons(db, *, class_id=None, teacher_id=None,
                       weekday=None, lesson_ids=None) -> list[dict]:
    where = []
    params: list = []
    if class_id is not None:
        where.append("l.class_id = ?")
        params.append(class_id)
    if teacher_id is not None:
        where.append("l.teacher_id = ?")
        params.append(teacher_id)
    if weekday is not None:
        where.append("l.weekday = ?")
        params.append(weekday)
    if lesson_ids:
        placeholders = ",".join("?" * len(lesson_ids))
        where.append(f"l.id IN ({placeholders})")
        params.extend(lesson_ids)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    sql = f"""
        SELECT l.id, l.weekday, l.lesson_no, l.class_id,
               c.name AS class_name,
               l.subject_id, s.name AS subject,
               l.teacher_id, t.full_name AS teacher,
               l.room, l.kind,
               COALESCE(GROUP_CONCAT(g.id), '') AS group_ids,
               COALESCE(GROUP_CONCAT(g.code, '/'), '') AS group_codes
        FROM lessons l
        JOIN classes c ON c.id = l.class_id
        JOIN subjects s ON s.id = l.subject_id
        LEFT JOIN teachers t ON t.id = l.teacher_id
        LEFT JOIN lesson_groups lg ON lg.lesson_id = l.id
        LEFT JOIN groups g ON g.id = lg.group_id
        {where_sql}
        GROUP BY l.id
        ORDER BY l.weekday, l.lesson_no, l.id
    """
    cur = await db.execute(sql, params)
    result = []
    for r in await cur.fetchall():
        result.append({
            "id": r["id"],
            "weekday": r["weekday"],
            "lesson_no": r["lesson_no"],
            "class_id": r["class_id"],
            "class_name": r["class_name"],
            "subject_id": r["subject_id"],
            "subject": r["subject"],
            "teacher_id": r["teacher_id"],
            "teacher": r["teacher"],
            "room": r["room"],
            "kind": r["kind"],
            "groups": _parse_ids(r["group_ids"]),
            "group_codes": r["group_codes"],
        })
    return result


async def load_substitutions(db, d: date) -> list[dict]:
    cur = await db.execute(
        """
        SELECT sb.id, sb.class_id, c.name AS class_name, sb.lesson_no,
               sb.base_lesson_id, sb.kind,
               sb.new_teacher_id, nt.full_name AS new_teacher,
               sb.new_subject_id, ns.name AS new_subject,
               sb.new_room, sb.comment,
               COALESCE(GROUP_CONCAT(sg.group_id), '') AS group_ids
        FROM substitutions sb
        JOIN classes c ON c.id = sb.class_id
        LEFT JOIN teachers nt ON nt.id = sb.new_teacher_id
        LEFT JOIN subjects ns ON ns.id = sb.new_subject_id
        LEFT JOIN substitution_groups sg ON sg.substitution_id = sb.id
        WHERE sb.date = ? AND sb.status = 'active'
        GROUP BY sb.id
        ORDER BY sb.lesson_no, sb.id
        """,
        (d.isoformat(),),
    )
    result = []
    for r in await cur.fetchall():
        result.append({
            "id": r["id"],
            "class_id": r["class_id"],
            "class_name": r["class_name"],
            "lesson_no": r["lesson_no"],
            "base_lesson_id": r["base_lesson_id"],
            "kind": r["kind"],
            "new_teacher_id": r["new_teacher_id"],
            "new_teacher": r["new_teacher"],
            "new_subject": r["new_subject"],
            "new_room": r["new_room"],
            "comment": r["comment"],
            "groups": _parse_ids(r["group_ids"]),
        })
    return result


async def get_non_school(db, d: date, class_id):
    """Неучебный день (каникулы, праздник, ЕГЭ). Для class_id=None
    учитываются только записи на всю школу."""
    cur = await db.execute(
        """
        SELECT reason, comment FROM non_school_days
        WHERE date_from <= ? AND date_to >= ?
          AND (class_id IS NULL OR class_id = ?)
        ORDER BY id DESC LIMIT 1
        """,
        (d.isoformat(), d.isoformat(), class_id),
    )
    return await cur.fetchone()


def format_non_school(ns) -> str:
    text = f"🚫 <b>Занятий нет:</b> {html.escape(ns['reason'])}"
    if ns["comment"]:
        text += f"\n💬 {html.escape(ns['comment'])}"
    return text


# ---------- Отбор уроков для пользователя ----------

def _visible(lesson_groups: set, user_groups: set) -> bool:
    """Урок виден, если он у всего класса или группа ученика совпала."""
    return not lesson_groups or bool(lesson_groups & user_groups)


def _parallel_filter(lessons: list[dict], teacher_ids: set) -> list[dict]:
    """Если несколько учителей ведут один предмет одновременно,
    оставляем тех, кого выбрал пользователь."""
    if not teacher_ids:
        return lessons
    buckets: dict = {}
    for lesson in lessons:
        key = (lesson["lesson_no"], lesson["subject_id"],
               frozenset(lesson["groups"]))
        buckets.setdefault(key, []).append(lesson)
    result = []
    for items in buckets.values():
        teachers = {i["teacher_id"] for i in items}
        if len(teachers) > 1 and teachers & teacher_ids:
            items = [i for i in items if i["teacher_id"] in teacher_ids]
        result.extend(items)
    result.sort(key=lambda x: (x["lesson_no"], x["id"]))
    return result


async def find_parallel_subjects(db, class_id: int, group_ids: set) -> dict:
    """Предметы, которые у класса идут у нескольких учителей одновременно."""
    lessons = await load_lessons(db, class_id=class_id)
    lessons = [l for l in lessons if _visible(l["groups"], group_ids)]
    buckets: dict = {}
    for lesson in lessons:
        key = (lesson["weekday"], lesson["lesson_no"], lesson["subject_id"],
               frozenset(lesson["groups"]))
        buckets.setdefault(key, []).append(lesson)
    result: dict = {}
    for items in buckets.values():
        teachers = {i["teacher_id"] for i in items if i["teacher_id"]}
        if len(teachers) > 1:
            entry = result.setdefault(
                items[0]["subject_id"],
                {"subject": items[0]["subject"], "teachers": {}})
            for i in items:
                if i["teacher_id"]:
                    entry["teachers"][i["teacher_id"]] = i["teacher"]
    return result


# ---------- Сборка и применение замен ----------

def _item_from_lesson(lesson: dict, bells: dict) -> dict:
    return {
        "lesson_no": lesson["lesson_no"],
        "time": bells.get(lesson["lesson_no"], ""),
        "subject": lesson["subject"],
        "teacher": lesson["teacher"],
        "room": lesson["room"],
        "group_codes": lesson["group_codes"],
        "class_name": lesson["class_name"],
        "status": "ok",
        "was": None,
        "comment": None,
    }


def _item_from_sub_added(sub: dict, bells: dict) -> dict:
    return {
        "lesson_no": sub["lesson_no"],
        "time": bells.get(sub["lesson_no"], ""),
        "subject": sub["new_subject"] or "Урок",
        "teacher": sub["new_teacher"],
        "room": sub["new_room"],
        "group_codes": "",
        "class_name": sub["class_name"],
        "status": "added",
        "was": None,
        "comment": sub["comment"],
    }


def _describe(item: dict) -> str:
    text = item["subject"]
    if item.get("group_codes"):
        text += f" [{item['group_codes']}]"
    extra = []
    if item.get("teacher"):
        extra.append(item["teacher"])
    if item.get("room"):
        extra.append(f"каб. {item['room']}")
    if extra:
        text += " — " + ", ".join(extra)
    return text


def _apply_sub(item: dict, sub: dict) -> dict:
    new = dict(item)
    new["was"] = _describe(item)
    new["comment"] = sub["comment"]
    kind = sub["kind"]
    if kind == "cancel":
        new["status"] = "cancel"
        return new
    new["status"] = "changed"
    if kind == "self_study":
        new["subject"] = sub["new_subject"] or "Самоподготовка"
        new["teacher"] = sub["new_teacher"]
    else:
        if sub["new_subject"]:
            new["subject"] = sub["new_subject"]
        if sub["new_teacher"]:
            new["teacher"] = sub["new_teacher"]
    if sub["new_room"]:
        new["room"] = sub["new_room"]
    return new


def _build_items(lessons: list[dict], class_subs: list[dict],
                 bells: dict, user_groups=None) -> list[dict]:
    by_base = {s["base_lesson_id"]: s for s in class_subs
               if s["base_lesson_id"]}
    items = []
    for lesson in lessons:
        item = _item_from_lesson(lesson, bells)
        sub = by_base.get(lesson["id"])
        items.append(_apply_sub(item, sub) if sub else item)
    for sub in class_subs:
        if sub["base_lesson_id"] is None:
            if user_groups is None or _visible(sub["groups"], user_groups):
                items.append(_item_from_sub_added(sub, bells))
    items.sort(key=lambda x: x["lesson_no"])
    return items


async def teacher_day_items(db, teacher_id: int, d: date,
                            bells: dict, subs: list[dict]) -> list[dict]:
    lessons = await load_lessons(
        db, teacher_id=teacher_id, weekday=d.isoweekday())
    own_ids = {l["id"] for l in lessons}
    by_base = {s["base_lesson_id"]: s for s in subs if s["base_lesson_id"]}
    items = []
    for lesson in lessons:
        item = _item_from_lesson(lesson, bells)
        sub = by_base.get(lesson["id"])
        if sub:
            new = _apply_sub(item, sub)
            if (new["status"] == "changed" and sub["new_teacher_id"]
                    and sub["new_teacher_id"] != teacher_id):
                new["status"] = "released"
            items.append(new)
        else:
            items.append(item)

    for sub in subs:
        if sub["new_teacher_id"] != teacher_id:
            continue
        if sub["base_lesson_id"] in own_ids:
            continue
        base = None
        if sub["base_lesson_id"]:
            found = await load_lessons(db, lesson_ids=[sub["base_lesson_id"]])
            base = found[0] if found else None
        if base:
            new = _apply_sub(_item_from_lesson(base, bells), sub)
            new["status"] = "added"
        else:
            new = _item_from_sub_added(sub, bells)
        items.append(new)

    items.sort(key=lambda x: x["lesson_no"])
    return items


# ---------- Оформление текста ----------

def format_item(it: dict, show_class: bool = False) -> str:
    cls = ""
    if show_class and it.get("class_name"):
        cls = " " + html.escape(it["class_name"])
    tag = ""
    if it.get("group_codes"):
        tag = f" [{html.escape(it['group_codes'])}]"
    main = f"{html.escape(it['subject'])}{cls}{tag}"

    extra = []
    if it.get("teacher"):
        extra.append(html.escape(it["teacher"]))
    if it.get("room"):
        extra.append(f"каб. {html.escape(it['room'])}")
    tail = f" — {', '.join(extra)}" if extra else ""

    head = f"{it['lesson_no']}. {it['time']}"
    status = it["status"]
    if status == "ok":
        line = f"{head} {main}{tail}"
    elif status == "cancel":
        line = f"⚠️ {head} <s>{main}</s> — <b>ОТМЕНА</b>"
    elif status == "released":
        line = f"⚠️ {head} {main} — заменяет: {', '.join(extra)}"
    elif status == "added":
        line = f"⚠️ {head} <b>{main}</b>{tail} <i>(добавлен)</i>"
    else:
        line = f"⚠️ {head} <b>{main}</b>{tail}"

    if it.get("was") and status in ("changed", "released", "added"):
        line += f"\n      <i>было: {html.escape(it['was'])}</i>"
    if it.get("comment"):
        line += f"\n      💬 {html.escape(it['comment'])}"
    return line


def sub_label(sub: dict) -> str:
    codes = [c for c in sub["group_codes"] if c]
    if codes:
        return f"{sub['class_name']} ({', '.join(codes)})"
    return sub["class_name"]


def _join(header: str, lines: list[str]) -> str:
    parts = ([header] if header else []) + lines
    return "\n".join(parts)


# ---------- Готовые тексты для бота ----------

async def render_user_day(db, user_id: int, d: date,
                          only_changes: bool = False) -> tuple[str, bool]:
    """Расписание пользователя на день. Возвращает (текст, есть_изменения)."""
    wd = d.isoweekday()
    title = f"📅 <b>{DAY_FULL[wd]}, {d:%d.%m.%Y}</b>"
    if wd > 5:
        if only_changes:
            return "", False
        return f"{title}\n🏖 Выходной день", False

    subscriptions = await get_subscriptions(db, user_id)
    link = await get_teacher_link(db, user_id)
    if not subscriptions and not link:
        if only_changes:
            return "", False
        return ("Вы ещё не выбрали класс. Откройте «Профиль» и "
                "добавьте класс."), False

    bells = await get_bells(db)
    subs = await load_substitutions(db, d)
    multi = len(subscriptions) + (1 if link else 0) > 1
    blocks: list[str] = []
    changed = False

    for sub in subscriptions:
        header = ""
        if multi:
            header = f"👤 <b>{html.escape(sub_label(sub))}</b>"
        ns = await get_non_school(db, d, sub["class_id"])
        if ns:
            changed = True
            blocks.append(_join(header, [format_non_school(ns)]))
            continue
        lessons = await load_lessons(
            db, class_id=sub["class_id"], weekday=wd)
        lessons = [l for l in lessons
                   if _visible(l["groups"], sub["group_ids"])]
        lessons = _parallel_filter(lessons, sub["teacher_ids"])
        class_subs = [s for s in subs if s["class_id"] == sub["class_id"]]
        items = _build_items(lessons, class_subs, bells, sub["group_ids"])
        if any(i["status"] != "ok" for i in items):
            changed = True
        lines = [format_item(i) for i in items
                 if not (only_changes and i["status"] == "ok")]
        if not lines:
            if only_changes:
                continue
            lines = ["Уроков нет"]
        blocks.append(_join(header, lines))

    if link:
        header = f"🧑‍🏫 <b>{html.escape(link['full_name'])}</b>"
        if link["status"] == "approved":
            ns = await get_non_school(db, d, None)
            if ns:
                changed = True
                blocks.append(_join(header, [format_non_school(ns)]))
            else:
                items = await teacher_day_items(
                    db, link["teacher_id"], d, bells, subs)
                if any(i["status"] != "ok" for i in items):
                    changed = True
                lines = [format_item(i, show_class=True) for i in items
                         if not (only_changes and i["status"] == "ok")]
                if lines or not only_changes:
                    blocks.append(_join(header, lines or ["Уроков нет"]))
        elif not only_changes:
            if link["status"] == "pending":
                note = "🕓 Заявка ожидает подтверждения администратором."
            else:
                note = "❌ Заявка учителя отклонена администратором."
            blocks.append(_join(header, [note]))

    if only_changes and not blocks:
        return "", False
    return title + "\n\n" + "\n\n".join(blocks), changed


async def render_teacher_day(db, teacher_id: int, d: date) -> str:
    wd = d.isoweekday()
    title = f"📅 <b>{DAY_FULL[wd]}, {d:%d.%m.%Y}</b>"
    if wd > 5:
        return f"{title}\n🏖 Выходной день"
    ns = await get_non_school(db, d, None)
    if ns:
        return f"{title}\n{format_non_school(ns)}"
    bells = await get_bells(db)
    subs = await load_substitutions(db, d)
    items = await teacher_day_items(db, teacher_id, d, bells, subs)
    if not items:
        return f"{title}\nУроков нет"
    lines = [format_item(i, show_class=True) for i in items]
    return title + "\n" + "\n".join(lines)


async def build_school_pages(db, d: date) -> list[str]:
    wd = d.isoweekday()
    title = f"🏫 <b>Вся школа — {DAY_FULL[wd]}, {d:%d.%m.%Y}</b>"
    if wd > 5:
        return [f"{title}\n🏖 Выходной день"]
    ns = await get_non_school(db, d, None)
    if ns:
        return [f"{title}\n{format_non_school(ns)}"]

    bells = await get_bells(db)
    subs = await load_substitutions(db, d)
    all_lessons = await load_lessons(db, weekday=wd)
    classes = await get_classes(db)

    blocks = []
    for c in classes:
        lessons = [l for l in all_lessons if l["class_id"] == c["id"]]
        class_subs = [s for s in subs if s["class_id"] == c["id"]]
        items = _build_items(lessons, class_subs, bells)
        lines = [format_item(i) for i in items] or ["— уроков нет"]
        blocks.append(
            f"<b>━━ {html.escape(c['name'])} ━━</b>\n" + "\n".join(lines))

    pages: list[str] = []
    current = title
    for block in blocks:
        if len(current) + len(block) + 2 > 3600:
            pages.append(current)
            current = ""
        current = f"{current}\n\n{block}" if current else block
    pages.append(current)
    return pages
