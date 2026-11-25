from contextlib import asynccontextmanager
from datetime import datetime

from config import SUPER_ADMIN_IDS, TIMEZONE
from database.db import get_db

GROUP_ORDER = {"profile": 0, "pe": 1, "fr_tech": 2}
TOGGLE_FIELDS = {"notifications_on", "evening_digest_on"}


def now_str() -> str:
    return datetime.now(TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")


@asynccontextmanager
async def session():
    """Открывает соединение с базой и закрывает его после использования."""
    db = await get_db()
    try:
        yield db
    finally:
        await db.close()


# ---------- Пользователи ----------

async def get_user(db, user_id: int):
    cur = await db.execute(
        "SELECT * FROM users WHERE telegram_id = ?", (user_id,))
    return await cur.fetchone()


async def upsert_user(db, user_id: int, username, full_name, role: str) -> None:
    await db.execute(
        """
        INSERT INTO users (telegram_id, username, full_name, role, registered_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(telegram_id) DO UPDATE SET
            username = excluded.username,
            full_name = excluded.full_name,
            role = excluded.role,
            bot_blocked = 0
        """,
        (user_id, username, full_name, role, now_str()),
    )


async def delete_user(db, user_id: int) -> None:
    await db.execute("DELETE FROM users WHERE telegram_id = ?", (user_id,))


async def toggle_user_flag(db, user_id: int, field: str) -> bool:
    if field not in TOGGLE_FIELDS:
        raise ValueError(f"Недопустимое поле: {field}")
    await db.execute(
        f"UPDATE users SET {field} = 1 - {field} WHERE telegram_id = ?",
        (user_id,))
    cur = await db.execute(
        f"SELECT {field} AS value FROM users WHERE telegram_id = ?",
        (user_id,))
    row = await cur.fetchone()
    return bool(row["value"]) if row else False


# ---------- Классы и группы ----------

async def get_classes(db):
    cur = await db.execute(
        "SELECT id, name, grade FROM classes ORDER BY grade, name")
    return await cur.fetchall()


async def get_class(db, class_id: int):
    cur = await db.execute(
        "SELECT id, name, grade FROM classes WHERE id = ?", (class_id,))
    return await cur.fetchone()


async def get_class_dimensions(db, class_id: int) -> list[dict]:
    """Группы класса, которые реально используются в уроках,
    собранные по видам деления (профиль, физкультура, технология)."""
    cur = await db.execute(
        """
        SELECT DISTINCT g.id, g.dimension, g.code, g.title
        FROM groups g
        JOIN lesson_groups lg ON lg.group_id = g.id
        WHERE g.class_id = ?
        ORDER BY g.code
        """,
        (class_id,),
    )
    by_dimension: dict[str, list[dict]] = {}
    for r in await cur.fetchall():
        by_dimension.setdefault(r["dimension"], []).append(
            {"id": r["id"], "code": r["code"], "title": r["title"]})
    ordered = sorted(by_dimension.items(),
                     key=lambda item: GROUP_ORDER.get(item[0], 99))
    return [{"dimension": dim, "groups": groups} for dim, groups in ordered]


# ---------- Учителя ----------

async def get_teachers(db):
    cur = await db.execute(
        "SELECT id, full_name FROM teachers WHERE is_active = 1 "
        "ORDER BY full_name")
    return await cur.fetchall()


async def get_teacher(db, teacher_id: int):
    cur = await db.execute(
        "SELECT id, full_name FROM teachers WHERE id = ?", (teacher_id,))
    return await cur.fetchone()


async def get_teacher_link(db, user_id: int):
    cur = await db.execute(
        """
        SELECT tl.user_id, tl.teacher_id, tl.status, t.full_name
        FROM teacher_links tl
        JOIN teachers t ON t.id = tl.teacher_id
        WHERE tl.user_id = ?
        """,
        (user_id,),
    )
    return await cur.fetchone()


async def create_teacher_link(db, user_id: int, teacher_id: int) -> None:
    await db.execute(
        "INSERT OR REPLACE INTO teacher_links "
        "(user_id, teacher_id, status, confirmed_by, created_at) "
        "VALUES (?, ?, 'pending', NULL, ?)",
        (user_id, teacher_id, now_str()),
    )


async def set_teacher_link_status(db, user_id: int, status: str,
                                  admin_id: int) -> None:
    await db.execute(
        "UPDATE teacher_links SET status = ?, confirmed_by = ? "
        "WHERE user_id = ?",
        (status, admin_id, user_id),
    )


# ---------- Подписки на классы (ученики и дети) ----------

async def add_subscription(db, user_id: int, class_id: int,
                           group_ids, teacher_ids) -> int:
    cur = await db.execute(
        "INSERT INTO user_subscriptions (user_id, class_id) VALUES (?, ?)",
        (user_id, class_id),
    )
    sub_id = cur.lastrowid
    for group_id in set(group_ids):
        await db.execute(
            "INSERT OR IGNORE INTO subscription_groups "
            "(subscription_id, group_id) VALUES (?, ?)",
            (sub_id, group_id),
        )
    for teacher_id in set(teacher_ids):
        await db.execute(
            "INSERT OR IGNORE INTO subscription_teachers "
            "(subscription_id, teacher_id) VALUES (?, ?)",
            (sub_id, teacher_id),
        )
    return sub_id


async def get_subscriptions(db, user_id: int) -> list[dict]:
    cur = await db.execute(
        """
        SELECT us.id, us.class_id, c.name AS class_name
        FROM user_subscriptions us
        JOIN classes c ON c.id = us.class_id
        WHERE us.user_id = ?
        ORDER BY us.id
        """,
        (user_id,),
    )
    result = []
    for r in await cur.fetchall():
        gcur = await db.execute(
            """
            SELECT g.id, g.code, g.title
            FROM subscription_groups sg
            JOIN groups g ON g.id = sg.group_id
            WHERE sg.subscription_id = ?
            ORDER BY g.code
            """,
            (r["id"],),
        )
        groups = await gcur.fetchall()
        tcur = await db.execute(
            """
            SELECT t.id, t.full_name
            FROM subscription_teachers st
            JOIN teachers t ON t.id = st.teacher_id
            WHERE st.subscription_id = ?
            ORDER BY t.full_name
            """,
            (r["id"],),
        )
        teachers = await tcur.fetchall()
        result.append({
            "id": r["id"],
            "class_id": r["class_id"],
            "class_name": r["class_name"],
            "group_ids": {g["id"] for g in groups},
            "group_codes": [g["code"] for g in groups],
            "group_titles": [g["title"] for g in groups],
            "teacher_ids": {t["id"] for t in teachers},
            "teacher_names": [t["full_name"] for t in teachers],
        })
    return result


async def delete_subscription(db, sub_id: int, user_id: int) -> None:
    await db.execute(
        "DELETE FROM user_subscriptions WHERE id = ? AND user_id = ?",
        (sub_id, user_id),
    )


# ---------- Админы, обращения, журнал ----------

async def is_admin(db, user_id: int) -> bool:
    if user_id in SUPER_ADMIN_IDS:
        return True
    cur = await db.execute(
        "SELECT 1 FROM admins WHERE telegram_id = ?", (user_id,))
    return await cur.fetchone() is not None


async def get_admin_ids(db) -> list[int]:
    cur = await db.execute("SELECT telegram_id FROM admins")
    ids = set(SUPER_ADMIN_IDS)
    for r in await cur.fetchall():
        ids.add(r["telegram_id"])
    return sorted(ids)


async def save_support_message(db, user_id: int, text: str) -> int:
    cur = await db.execute(
        "INSERT INTO support_messages (user_id, text, created_at) "
        "VALUES (?, ?, ?)",
        (user_id, text, now_str()),
    )
    return cur.lastrowid


async def log_action(db, admin_id: int, action: str, details: str = "") -> None:
    await db.execute(
        "INSERT INTO action_log (admin_id, action, details, created_at) "
        "VALUES (?, ?, ?, ?)",
        (admin_id, action, details, now_str()),
    )
