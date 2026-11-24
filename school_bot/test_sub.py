import asyncio
import sys
from datetime import timedelta

from config import SUPER_ADMIN_ID
from database.repo import now_str, session
from services.schedule import load_lessons, next_school_days, today_msk

MARK = "ТЕСТ (можно удалить)"


async def add() -> None:
    day = next_school_days(today_msk() + timedelta(days=1), 1)[0]
    async with session() as db:
        cur = await db.execute("SELECT id FROM classes WHERE name = '7А'")
        cls = await cur.fetchone()
        lessons = await load_lessons(
            db, class_id=cls["id"], weekday=day.isoweekday())
        whole = [l for l in lessons if not l["groups"]]
        if len(whole) < 2:
            print("Не хватает уроков у 7А в этот день")
            return
        first, second = whole[0], whole[1]
        await db.execute(
            "INSERT INTO substitutions (date, class_id, lesson_no, "
            "base_lesson_id, kind, new_room, comment, status, created_by, "
            "created_at) VALUES (?, ?, ?, ?, 'room', '99', ?, 'active', ?, ?)",
            (day.isoformat(), cls["id"], first["lesson_no"], first["id"],
             MARK, SUPER_ADMIN_ID, now_str()))
        await db.execute(
            "INSERT INTO substitutions (date, class_id, lesson_no, "
            "base_lesson_id, kind, comment, status, created_by, created_at) "
            "VALUES (?, ?, ?, ?, 'cancel', ?, 'active', ?, ?)",
            (day.isoformat(), cls["id"], second["lesson_no"], second["id"],
             MARK, SUPER_ADMIN_ID, now_str()))
        await db.commit()
    print(f"Добавлено на {day:%d.%m.%Y}: урок {first['lesson_no']} "
          f"(кабинет 99) и урок {second['lesson_no']} (отмена)")


async def remove() -> None:
    async with session() as db:
        await db.execute("DELETE FROM substitutions WHERE comment = ?", (MARK,))
        await db.commit()
    print("Тестовые замены удалены")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "add":
        asyncio.run(add())
    elif command == "remove":
        asyncio.run(remove())
    else:
        print("Использование: python test_sub.py add | remove")
