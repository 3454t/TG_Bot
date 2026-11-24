import asyncio
import importlib
import logging
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommandScopeChat, ErrorEvent

from config import BOT_TOKEN, LOG_DIR
from database.db import init_db
from database.repo import get_admin_ids, session
from handlers import (chat_member, menu, profile, registration,
                      teacher_links)
from handlers.admin_common import ADMIN_COMMANDS, USER_COMMANDS
from services.chat_cleanup import ChatCleanupMiddleware
from services.scheduler import run_scheduler

logger = logging.getLogger("main")

ADMIN_MODULES = [
    "admin_menu", "admin_super", "admin_subs", "admin_sublist", "admin_nsd",
    "admin_support", "admin_base", "admin_tools",
]
LAST_MODULES = ["admin_denied"]


def setup_logging() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    file_handler = RotatingFileHandler(
        LOG_DIR / "bot.log", maxBytes=1_000_000, backupCount=3,
        encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_handler)
    root.addHandler(console_handler)


def load_router(name: str):
    """Подключает handlers.<name>, если файл уже создан."""
    try:
        module = importlib.import_module(f"handlers.{name}")
    except ModuleNotFoundError as error:
        if error.name == f"handlers.{name}":
            logger.info("Модуль handlers.%s пока не создан, пропускаем", name)
            return None
        raise
    return module.router


async def setup_commands(bot: Bot) -> None:
    await bot.set_my_commands(USER_COMMANDS)
    async with session() as db:
        admin_ids = await get_admin_ids(db)
    for admin_id in admin_ids:
        try:
            await bot.set_my_commands(
                ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
        except TelegramAPIError as error:
            logger.warning(
                "Не удалось настроить команды для админа %s: %s",
                admin_id, error)


async def main() -> None:
    setup_logging()
    await init_db()

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    cleanup = ChatCleanupMiddleware()
    dp.message.outer_middleware(cleanup)
    dp.callback_query.outer_middleware(cleanup)

    # Порядок важен: сначала команды /start и /menu.
    dp.include_router(chat_member.router)
    dp.include_router(registration.router)
    dp.include_router(teacher_links.router)
    dp.include_router(profile.router)
    dp.include_router(menu.router)
    for name in ADMIN_MODULES + LAST_MODULES:
        router = load_router(name)
        if router is not None:
            dp.include_router(router)

    @dp.error()
    async def on_error(event: ErrorEvent) -> bool:
        logger.error(
            "Необработанная ошибка: %s", event.exception,
            exc_info=event.exception)
        return True

    await setup_commands(bot)
    await bot.delete_webhook(drop_pending_updates=True)

    me = await bot.get_me()
    logger.info("Бот запущен: @%s", me.username)
    scheduler_task = asyncio.create_task(run_scheduler(bot))
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")
