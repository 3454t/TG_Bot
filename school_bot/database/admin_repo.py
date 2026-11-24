from database.repo import now_str


async def get_admins(db):
    cur = await db.execute(
        "SELECT telegram_id, added_by, added_at FROM admins "
        "ORDER BY added_at, telegram_id")
    return await cur.fetchall()


async def admin_exists(db, user_id: int) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM admins WHERE telegram_id = ?", (user_id,))
    return await cur.fetchone() is not None


async def add_admin(db, user_id: int, added_by: int) -> None:
    await db.execute(
        "INSERT INTO admins (telegram_id, added_by, added_at) "
        "VALUES (?, ?, ?)",
        (user_id, added_by, now_str()),
    )


async def remove_admin(db, user_id: int) -> None:
    await db.execute("DELETE FROM admins WHERE telegram_id = ?", (user_id,))


async def get_recent_actions(db, limit: int = 30):
    cur = await db.execute(
        "SELECT admin_id, action, details, created_at FROM action_log "
        "ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return await cur.fetchall()


async def get_stats(db) -> dict:
    stats: dict = {}

    cur = await db.execute("SELECT COUNT(*) AS n FROM users")
    stats["total"] = (await cur.fetchone())["n"]

    cur = await db.execute(
        "SELECT role, COUNT(*) AS n FROM users GROUP BY role")
    stats["roles"] = {r["role"]: r["n"] for r in await cur.fetchall()}

    cur = await db.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN notifications_on = 1 THEN 1 ELSE 0 END), 0)
                   AS notif_on,
               COALESCE(SUM(CASE WHEN bot_blocked = 1 THEN 1 ELSE 0 END), 0)
                   AS blocked
        FROM users
        """
    )
    row = await cur.fetchone()
    stats["notif_on"] = row["notif_on"]
    stats["blocked"] = row["blocked"]

    cur = await db.execute(
        "SELECT status, COUNT(*) AS n FROM teacher_links GROUP BY status")
    stats["links"] = {r["status"]: r["n"] for r in await cur.fetchall()}

    cur = await db.execute(
        """
        SELECT c.name,
               COUNT(DISTINCT us.user_id) AS total,
               COUNT(DISTINCT CASE WHEN u.role = 'student'
                                   THEN us.user_id END) AS students,
               COUNT(DISTINCT CASE WHEN u.role = 'parent'
                                   THEN us.user_id END) AS parents,
               COUNT(DISTINCT CASE WHEN u.role = 'teacher'
                                   THEN us.user_id END) AS teachers
        FROM classes c
        LEFT JOIN user_subscriptions us ON us.class_id = c.id
        LEFT JOIN users u ON u.telegram_id = us.user_id
        GROUP BY c.id
        ORDER BY c.grade, c.name
        """
    )
    stats["classes"] = [dict(r) for r in await cur.fetchall()]
    return stats
