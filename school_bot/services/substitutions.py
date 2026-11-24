from datetime import date

from database.repo import now_str


async def get_or_create_subject(db, name: str) -> int:
    cur = await db.execute(
        "SELECT id FROM subjects WHERE name = ? COLLATE NOCASE", (name,))
    row = await cur.fetchone()
    if row:
        return row["id"]
    cur = await db.execute("INSERT INTO subjects (name) VALUES (?)", (name,))
    return cur.lastrowid


async def create_substitution(db, *, d: date, class_id: int, lesson_no: int,
                              base_lesson_id, kind: str, new_teacher_id,
                              new_subject_id, new_room, comment,
                              group_ids, created_by: int) -> int:
    cur = await db.execute(
        "INSERT INTO substitutions (date, class_id, lesson_no, "
        "base_lesson_id, kind, new_teacher_id, new_subject_id, new_room, "
        "comment, status, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (d.isoformat(), class_id, lesson_no, base_lesson_id, kind,
         new_teacher_id, new_subject_id, new_room, comment,
         created_by, now_str()),
    )
    sub_id = cur.lastrowid
    for group_id in group_ids or []:
        await db.execute(
            "INSERT OR IGNORE INTO substitution_groups "
            "(substitution_id, group_id) VALUES (?, ?)", (sub_id, group_id))
    return sub_id
