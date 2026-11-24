import asyncio
import html
import logging
from datetime import date

from aiogram.exceptions import (TelegramAPIError, TelegramForbiddenError,
                                TelegramRetryAfter)

from database.repo import now_str, session
from handlers.common import split_text
from services.schedule import (_apply_sub, _item_from_lesson,
                               _item_from_sub_added, format_item, get_bells,
                               load_lessons, load_substitutions)

logger = logging.getLogger(__name__)

SEND_DELAY = 0.05  # пауза между сообщениями, лимит Telegram ~30 в секунду
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница",
            "суббота", "воскресенье"]


def fmt_day(d: date) -> str:
    return f"{d:%d.%m} ({WEEKDAYS[d.isoweekday() - 1]})"


# ---------- Отправка ----------

async def send_one(bot, user_id: int, text: str) -> tuple[str, str | None]:
    """Отправляет текст пользователю. Возвращает (статус, ошибка)."""
    for _ in range(2):
        try:
            for chunk in split_text(text):
                await bot.send_message(user_id, chunk)
            return "sent", None
        except TelegramRetryAfter as error:
            await asyncio.sleep(error.retry_after + 1)
        except TelegramForbiddenError:
            return "blocked", "forbidden"
        except TelegramAPIError as error:
            return "failed", str(error)[:200]
    return "failed", "retry_after"


async def log_results(results: list[tuple[int, str, str | None]],
                      kind: str, related_id: int) -> None:
    if not results:
        return
    async with session() as db:
        for user_id, status, error in results:
            await db.execute(
                "INSERT INTO notifications_log (user_id, kind, related_id, "
                "status, error, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, kind, related_id, status, error, now_str()))
            if status == "blocked":
                await db.execute(
                    "UPDATE users SET bot_blocked = 1 WHERE telegram_id = ?",
                    (user_id,))
        await db.commit()


async def broadcast(bot, recipients, text: str, kind: str,
                    related_id: int) -> int:
    results = []
    for user_id in recipients:
        status, error = await send_one(bot, user_id, text)
        results.append((user_id, status, error))
        await asyncio.sleep(SEND_DELAY)
    await log_results(results, kind, related_id)
    sent = sum(1 for _, status, _ in results if status == "sent")
    logger.info("Рассылка %s #%s: отправлено %s из %s",
                kind, related_id, sent, len(results))
    return sent


# ---------- Замены ----------

async def load_subs(db, sub_ids: list[int]) -> list[tuple[date, dict]]:
    pairs = []
    for sub_id in sub_ids:
        cur = await db.execute(
            "SELECT date FROM substitutions WHERE id = ?", (sub_id,))
        row = await cur.fetchone()
        if row is None:
            continue
        d = date.fromisoformat(row["date"])
        for sub in await load_substitutions(db, d):
            if sub["id"] == sub_id:
                pairs.append((d, sub))
    return pairs


async def item_for(db, sub: dict, bells: dict) -> dict:
    if sub["base_lesson_id"]:
        found = await load_lessons(db, lesson_ids=[sub["base_lesson_id"]])
        if found:
            return _apply_sub(_item_from_lesson(found[0], bells), sub)
    return _item_from_sub_added(sub, bells)


async def _send_sub_message(bot, sub_ids: list[int], recipients,
                            title: str, kind: str) -> int:
    if not recipients or not sub_ids:
        return 0
    async with session() as db:
        bells = await get_bells(db)
        pairs = await load_subs(db, sub_ids)
        if not pairs:
            return 0
        lines = [format_item(await item_for(db, s, bells)) for _, s in pairs]
    d, first = pairs[0]
    text = (f"{title} на {fmt_day(d)}\n"
            f"Класс: <b>{html.escape(first['class_name'])}</b>\n"
            + "\n".join(lines))
    return await broadcast(bot, recipients, text, kind, sub_ids[0])


async def notify_substitution(bot, sub_ids: list[int],
                              recipients: dict[int, str]) -> int:
    return await _send_sub_message(
        bot, sub_ids, recipients, "🔔 <b>Замена</b>", "substitution")


async def notify_substitution_updated(bot, sub_id: int,
                                      recipients: dict[int, str]) -> int:
    return await _send_sub_message(
        bot, [sub_id], recipients, "✏️ <b>Замена изменена</b>",
        "substitution_updated")


async def notify_substitution_deleted(bot, sub: dict,
                                      recipients: dict[int, str]) -> int:
    if not recipients:
        return 0
    async with session() as db:
        cur = await db.execute(
            "SELECT date FROM substitutions WHERE id = ?", (sub["id"],))
        row = await cur.fetchone()
        if row is None:
            return 0
        d = date.fromisoformat(row["date"])
        bells = await get_bells(db)
        restored = None
        if sub["base_lesson_id"]:
            found = await load_lessons(
                db, lesson_ids=[sub["base_lesson_id"]])
            if found:
                restored = format_item(_item_from_lesson(found[0], bells))
        removed = format_item(_item_from_sub_added(sub, bells))
    lines = [
        f"↩️ <b>Замена отменена</b> на {fmt_day(d)}",
        f"Класс: <b>{html.escape(sub['class_name'])}</b>",
    ]
    if restored:
        lines += ["Урок снова проходит по расписанию:", restored]
    else:
        lines += ["Добавленный урок отменён:", removed]
    return await broadcast(
        bot, recipients, "\n".join(lines), "substitution_deleted", sub["id"])


# ---------- Неучебные дни ----------

async def notify_non_school(bot, nsd_id: int,
                            recipients: dict[int, str]) -> int:
    if not recipients:
        return 0
    async with session() as db:
        cur = await db.execute(
            "SELECT n.*, c.name AS class_name FROM non_school_days n "
            "LEFT JOIN classes c ON c.id = n.class_id WHERE n.id = ?",
            (nsd_id,))
        row = await cur.fetchone()
    if row is None:
        return 0
    a = date.fromisoformat(row["date_from"])
    b = date.fromisoformat(row["date_to"])
    period = f"{a:%d.%m.%Y}" if a == b else f"{a:%d.%m}–{b:%d.%m.%Y}"
    scope = (f"класс {html.escape(row['class_name'])}"
             if row["class_name"] else "вся школа")
    lines = [
        f"📅 <b>Неучебный день: {html.escape(row['reason'])}</b>",
        f"Период: {period}",
        f"Для кого: {scope}",
    ]
    if row["comment"]:
        lines.append(f"Комментарий: {html.escape(row['comment'])}")
    return await broadcast(
        bot, recipients, "\n".join(lines), "non_school", nsd_id)
