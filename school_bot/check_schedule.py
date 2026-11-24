import asyncio
import sys

from database.db import get_db

DAY_NAMES = {1: "Понедельник", 2: "Вторник", 3: "Среда",
             4: "Четверг", 5: "Пятница"}


async def show(class_name: str, day: int) -> None:
    db = await get_db()
    try:
        cur = await db.execute(
            "SELECT id FROM classes WHERE name = ?", (class_name,))
        cls = await cur.fetchone()
        if cls is None:
            print(f"Класс '{class_name}' не найден")
            return

        cur = await db.execute(
            """
            SELECT l.id, l.lesson_no, s.name AS subject,
                   t.full_name AS teacher, l.room, l.kind,
                   b.start_time, b.end_time
            FROM lessons l
            JOIN subjects s ON s.id = l.subject_id
            LEFT JOIN teachers t ON t.id = l.teacher_id
            LEFT JOIN bell_schedule b ON b.lesson_no = l.lesson_no
            WHERE l.class_id = ? AND l.weekday = ?
            ORDER BY l.lesson_no, l.id
            """,
            (cls["id"], day),
        )
        lessons = await cur.fetchall()

        print(f"\n{class_name}, {DAY_NAMES[day]}")
        print("-" * 60)
        if not lessons:
            print("Уроков нет")
            return

        for row in lessons:
            cur = await db.execute(
                "SELECT g.code FROM lesson_groups lg "
                "JOIN groups g ON g.id = lg.group_id WHERE lg.lesson_id = ?",
                (row["id"],),
            )
            codes = [g["code"] for g in await cur.fetchall()]
            groups = f" [{'/'.join(codes)}]" if codes else ""
            room = f", каб. {row['room']}" if row["room"] else ""
            print(
                f"{row['lesson_no']} ({row['start_time']}-{row['end_time']}) "
                f"{row['subject']}{groups} — {row['teacher']}{room}"
            )
    finally:
        await db.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Использование: python check_schedule.py 7А 1")
        print("Дни: 1=Пн, 2=Вт, 3=Ср, 4=Чт, 5=Пт")
        sys.exit(1)
    asyncio.run(show(sys.argv[1], int(sys.argv[2])))
