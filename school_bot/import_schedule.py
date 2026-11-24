import asyncio
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

from database.db import get_db, init_db

DATA_DIR = Path(__file__).resolve().parent / "data"

CLASSES = [
    ("5А", 5, "15"), ("5Б", 5, "22"),
    ("6А", 6, "49"), ("6Б", 6, "25"),
    ("7А", 7, "14"), ("7Б", 7, "26"),
    ("8А", 8, "23"), ("8Б", 8, "21"),
    ("9А", 9, "41"), ("9Б", 9, "24"),
    ("10А", 10, "37"), ("11А", 11, "35"),
]

GROUP_INFO = {
    "г": ("profile", "Гуманитарный профиль"),
    "т": ("profile", "Технический профиль"),
    "с": ("profile", "Социально-экономический профиль"),
    "мал": ("pe", "Физкультура: мальчики"),
    "дев": ("pe", "Физкультура: девочки"),
    "фт": ("fr_tech", "Технология (подгруппа)"),
}

BELLS = [
    (1, "09:00", "09:45"), (2, "09:55", "10:40"), (3, "10:55", "11:40"),
    (4, "12:00", "12:45"), (5, "12:55", "13:40"), (6, "13:50", "14:35"),
    (7, "14:45", "15:30"),
]

DAY_NAMES = {1: "Пн", 2: "Вт", 3: "Ср", 4: "Чт", 5: "Пт"}


def groups_for_grade(grade: int) -> list[str]:
    if grade <= 7:
        return ["фт"]
    if grade <= 9:
        return ["г", "т"]
    return ["с", "г", "т", "мал", "дев"]


def read_rows() -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    files = sorted(DATA_DIR.glob("lessons_*.csv"))
    if not files:
        errors.append("Не найдено ни одного файла data/lessons_*.csv")
        return rows, errors

    class_names = {c[0]: c[1] for c in CLASSES}
    for path in files:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for num, row in enumerate(reader, start=2):
                where = f"{path.name}, строка {num}"
                try:
                    day = int(row["day"])
                    lesson_no = int(row["lesson_no"])
                except (ValueError, TypeError):
                    errors.append(f"{where}: день или номер урока не число")
                    continue
                if day not in DAY_NAMES:
                    errors.append(f"{where}: день {day} не от 1 до 5")
                    continue
                if not 1 <= lesson_no <= 7:
                    errors.append(f"{where}: номер урока {lesson_no} не от 1 до 7")
                    continue
                cls = (row["class"] or "").strip()
                if cls not in class_names:
                    errors.append(f"{where}: неизвестный класс '{cls}'")
                    continue
                codes = [g for g in (row["groups"] or "").split("|") if g]
                allowed = groups_for_grade(class_names[cls])
                bad = [g for g in codes if g not in allowed]
                if bad:
                    errors.append(
                        f"{where}: группы {bad} недопустимы для класса {cls}"
                    )
                    continue
                kind = (row["kind"] or "normal").strip()
                if kind not in ("normal", "rov"):
                    errors.append(f"{where}: kind должен быть normal или rov")
                    continue
                teacher = (row["teacher"] or "").strip()
                subject = (row["subject"] or "").strip()
                if not teacher or not subject:
                    errors.append(f"{where}: пустой учитель или предмет")
                    continue
                rows.append({
                    "day": day, "lesson_no": lesson_no, "teacher": teacher,
                    "subject": subject, "class": cls, "groups": codes,
                    "room": (row["room"] or "").strip() or None, "kind": kind,
                    "where": where,
                })
    return rows, errors


def find_duplicates(rows: list[dict]) -> list[str]:
    seen = {}
    warnings = []
    for r in rows:
        key = (r["day"], r["lesson_no"], r["teacher"])
        if key in seen:
            warnings.append(
                f"Учитель {r['teacher']} дважды: {DAY_NAMES[r['day']]}, "
                f"урок {r['lesson_no']} ({seen[key]} и {r['where']})"
            )
        seen[key] = r["where"]
    return warnings


async def main() -> None:
    rows, errors = read_rows()
    if errors:
        print("НАЙДЕНЫ ОШИБКИ, база не изменена:")
        for e in errors:
            print(" -", e)
        sys.exit(1)

    warnings = find_duplicates(rows)

    await init_db()
    db = await get_db()
    try:
        for name, grade, room in CLASSES:
            await db.execute(
                "INSERT OR IGNORE INTO classes (name, grade, home_room) "
                "VALUES (?, ?, ?)", (name, grade, room))
        cur = await db.execute("SELECT id, name, grade FROM classes")
        class_rows = await cur.fetchall()
        class_id = {r["name"]: r["id"] for r in class_rows}

        for r in class_rows:
            for code in groups_for_grade(r["grade"]):
                dim, title = GROUP_INFO[code]
                await db.execute(
                    "INSERT OR IGNORE INTO groups "
                    "(class_id, dimension, code, title) VALUES (?, ?, ?, ?)",
                    (r["id"], dim, code, title))
        cur = await db.execute("SELECT id, class_id, code FROM groups")
        group_id = {(g["class_id"], g["code"]): g["id"]
                    for g in await cur.fetchall()}

        for n, start, end in BELLS:
            await db.execute(
                "INSERT OR REPLACE INTO bell_schedule "
                "(lesson_no, start_time, end_time) VALUES (?, ?, ?)",
                (n, start, end))

        await db.execute("DELETE FROM lesson_groups")
        await db.execute("DELETE FROM lessons")

        teacher_cache, subject_cache = {}, {}
        per_class_day = defaultdict(Counter)
        for r in rows:
            if r["teacher"] not in teacher_cache:
                await db.execute(
                    "INSERT OR IGNORE INTO teachers (full_name) VALUES (?)",
                    (r["teacher"],))
                cur = await db.execute(
                    "SELECT id FROM teachers WHERE full_name = ?",
                    (r["teacher"],))
                teacher_cache[r["teacher"]] = (await cur.fetchone())["id"]
            if r["subject"] not in subject_cache:
                await db.execute(
                    "INSERT OR IGNORE INTO subjects (name) VALUES (?)",
                    (r["subject"],))
                cur = await db.execute(
                    "SELECT id FROM subjects WHERE name = ?", (r["subject"],))
                subject_cache[r["subject"]] = (await cur.fetchone())["id"]

            cid = class_id[r["class"]]
            cur = await db.execute(
                "INSERT INTO lessons (weekday, lesson_no, class_id, "
                "subject_id, teacher_id, room, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r["day"], r["lesson_no"], cid,
                 subject_cache[r["subject"]], teacher_cache[r["teacher"]],
                 r["room"], r["kind"]))
            lesson_id = cur.lastrowid
            for code in r["groups"]:
                await db.execute(
                    "INSERT INTO lesson_groups (lesson_id, group_id) "
                    "VALUES (?, ?)", (lesson_id, group_id[(cid, code)]))
            per_class_day[r["class"]][r["day"]] += 1

        await db.commit()
    finally:
        await db.close()

    print(f"Загружено уроков: {len(rows)}")
    print(f"Учителей: {len(teacher_cache)}, предметов: {len(subject_cache)}")
    print("\nЗаписей по классам и дням (для сверки с бумагой):")
    days_present = sorted({r["day"] for r in rows})
    header = "Класс  " + "  ".join(DAY_NAMES[d] for d in days_present)
    print(header)
    for name, _, _ in CLASSES:
        cells = "  ".join(f"{per_class_day[name][d]:>2}" for d in days_present)
        print(f"{name:<6} {cells}")
    if warnings:
        print("\nПРЕДУПРЕЖДЕНИЯ (проверьте по бумаге):")
        for w in warnings:
            print(" -", w)


if __name__ == "__main__":
    asyncio.run(main())
