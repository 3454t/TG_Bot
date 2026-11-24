from datetime import date

from services.schedule import _parallel_filter, _visible, load_lessons


async def sub_recipients(db, *, class_id: int, d: date, base_lesson,
                         group_ids: set, teacher_ids: set) -> dict[int, str]:
    """Возвращает {telegram_id: роль} тех, кого касается замена.
    Только пользователи с включёнными уведомлениями, не заблокировавшие бота."""
    lessons = await load_lessons(
        db, class_id=class_id, weekday=d.isoweekday())

    cur = await db.execute(
        "SELECT us.id AS sub_id, us.user_id, u.role "
        "FROM user_subscriptions us "
        "JOIN users u ON u.telegram_id = us.user_id "
        "WHERE us.class_id = ? AND u.notifications_on = 1 "
        "AND u.bot_blocked = 0", (class_id,))
    subs = await cur.fetchall()

    cur = await db.execute(
        "SELECT sg.subscription_id, sg.group_id FROM subscription_groups sg "
        "JOIN user_subscriptions us ON us.id = sg.subscription_id "
        "WHERE us.class_id = ?", (class_id,))
    sub_groups: dict[int, set] = {}
    for r in await cur.fetchall():
        sub_groups.setdefault(r["subscription_id"], set()).add(r["group_id"])

    cur = await db.execute(
        "SELECT st.subscription_id, st.teacher_id FROM subscription_teachers st "
        "JOIN user_subscriptions us ON us.id = st.subscription_id "
        "WHERE us.class_id = ?", (class_id,))
    sub_teachers: dict[int, set] = {}
    for r in await cur.fetchall():
        sub_teachers.setdefault(r["subscription_id"], set()).add(r["teacher_id"])

    recipients: dict[int, str] = {}
    for s in subs:
        user_groups = sub_groups.get(s["sub_id"], set())
        user_teachers = sub_teachers.get(s["sub_id"], set())
        if base_lesson is not None:
            visible = [l for l in lessons
                       if _visible(l["groups"], user_groups)]
            visible = _parallel_filter(visible, user_teachers)
            if base_lesson["id"] not in {l["id"] for l in visible}:
                continue
        elif not _visible(group_ids, user_groups):
            continue
        recipients.setdefault(s["user_id"], s["role"])

    teacher_ids = {t for t in teacher_ids if t}
    if teacher_ids:
        placeholders = ",".join("?" * len(teacher_ids))
        cur = await db.execute(
            "SELECT tl.user_id FROM teacher_links tl "
            "JOIN users u ON u.telegram_id = tl.user_id "
            f"WHERE tl.status = 'approved' AND tl.teacher_id IN ({placeholders}) "
            "AND u.notifications_on = 1 AND u.bot_blocked = 0",
            list(teacher_ids))
        for r in await cur.fetchall():
            recipients[r["user_id"]] = "teacher"
    return recipients


async def recipients_for_sub(db, sub: dict, d: date) -> dict[int, str]:
    """Получатели уже сохранённой замены (sub — запись из load_substitutions)."""
    lesson = None
    if sub["base_lesson_id"]:
        found = await load_lessons(db, lesson_ids=[sub["base_lesson_id"]])
        lesson = found[0] if found else None
    teacher_ids = {sub["new_teacher_id"]}
    if lesson and lesson["teacher_id"]:
        teacher_ids.add(lesson["teacher_id"])
    return await sub_recipients(
        db, class_id=sub["class_id"], d=d, base_lesson=lesson,
        group_ids=set(sub["groups"]), teacher_ids=teacher_ids)


async def nsd_recipients(db, class_id) -> dict[int, str]:
    """Кому сообщать о неучебном дне: всем или подписчикам класса."""
    if class_id is None:
        cur = await db.execute(
            "SELECT telegram_id AS user_id, role FROM users "
            "WHERE notifications_on = 1 AND bot_blocked = 0")
    else:
        cur = await db.execute(
            "SELECT DISTINCT u.telegram_id AS user_id, u.role "
            "FROM user_subscriptions us "
            "JOIN users u ON u.telegram_id = us.user_id "
            "WHERE us.class_id = ? AND u.notifications_on = 1 "
            "AND u.bot_blocked = 0", (class_id,))
    return {r["user_id"]: r["role"] for r in await cur.fetchall()}
