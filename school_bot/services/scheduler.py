import asyncio
import logging
import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from database.db import DB_PATH
from database.repo import session
from services.notifications import SEND_DELAY, log_results, send_one
from services.schedule import render_user_day, today_msk

logger = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
DIGEST_START = time(19, 0)   # с этого времени уходит вечерняя сводка
DIGEST_END = time(22, 0)     # после этого времени сводку уже не шлём
CLEANUP_AT = time(3, 30)     # ночная очистка и копия базы
BACKUPS_KEEP = 7
CHECK_EVERY = 30             # секунд между проверками


async def get_setting(key: str):
    async with session() as db:
        cur = await db.execute(
            "SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
    return row["value"] if row else None


async def set_setting(key: str, value: str) -> None:
    async with session() as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, value))
        await db.commit()


# ---------- Вечерняя сводка ----------

async def digest_text(db, user_id: int, d) -> str:
    text, _ = await render_user_day(db, user_id, d)
    return f"🌙 <b>Вечерняя сводка</b>\n\n{text}" if text else ""


async def run_digest(bot) -> int:
    tomorrow = today_msk() + timedelta(days=1)
    if tomorrow.isoweekday() > 5:
        logger.info("Завтра выходной, вечерняя сводка не отправляется")
        return 0
    related = int(tomorrow.strftime("%Y%m%d"))

    async with session() as db:
        cur = await db.execute(
            "SELECT telegram_id FROM users "
            "WHERE evening_digest_on = 1 AND bot_blocked = 0")
        user_ids = [r["telegram_id"] for r in await cur.fetchall()]
        cur = await db.execute(
            "SELECT user_id FROM notifications_log WHERE kind = 'digest' "
            "AND related_id = ? AND status = 'sent'", (related,))
        already = {r["user_id"] for r in await cur.fetchall()}

    sent = 0
    buffer: list = []
    for user_id in user_ids:
        if user_id in already:
            continue
        async with session() as db:
            text = await digest_text(db, user_id, tomorrow)
        if not text:
            continue
        status, error = await send_one(bot, user_id, text)
        buffer.append((user_id, status, error))
        if status == "sent":
            sent += 1
        await asyncio.sleep(SEND_DELAY)
        if len(buffer) >= 25:
            await log_results(buffer, "digest", related)
            buffer = []
    await log_results(buffer, "digest", related)
    logger.info("Вечерняя сводка на %s: отправлено %s", tomorrow, sent)
    return sent


# ---------- Очистка и копия базы ----------

async def run_cleanup() -> int:
    today = today_msk()
    cutoff = (today - timedelta(days=1)).isoformat()
    async with session() as db:
        cur = await db.execute(
            "DELETE FROM substitutions WHERE date < ? "
            "OR (status = 'deleted' AND date < ?)",
            (cutoff, today.isoformat()))
        removed = cur.rowcount
        await db.execute(
            "DELETE FROM notifications_log "
            "WHERE created_at < datetime('now', '-30 days')")
        await db.commit()
    logger.info("Очистка: удалено старых замен %s", removed)
    return removed


def _backup_sync(dest) -> None:
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


async def run_backup():
    folder = DB_PATH.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"school_{today_msk():%Y-%m-%d}.db"
    await asyncio.to_thread(_backup_sync, dest)
    for old in sorted(folder.glob("school_*.db"))[:-BACKUPS_KEEP]:
        old.unlink()
    logger.info("Копия базы сохранена: %s", dest)
    return dest


# ---------- Цикл планировщика ----------

async def tick(bot) -> None:
    now = datetime.now(MSK)
    today = now.date().isoformat()

    if (DIGEST_START <= now.time() < DIGEST_END
            and await get_setting("last_digest") != today):
        await run_digest(bot)
        await set_setting("last_digest", today)

    if (now.time() >= CLEANUP_AT
            and await get_setting("last_cleanup") != today):
        await run_cleanup()
        await run_backup()
        await set_setting("last_cleanup", today)


async def run_scheduler(bot) -> None:
    logger.info("Планировщик запущен: сводка в %s МСК, очистка в %s МСК",
                DIGEST_START.strftime("%H:%M"), CLEANUP_AT.strftime("%H:%M"))
    while True:
        try:
            await tick(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка в планировщике")
        await asyncio.sleep(CHECK_EVERY)
