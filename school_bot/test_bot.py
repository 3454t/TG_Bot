import asyncio
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
SUPER_ADMIN_ID = os.getenv("SUPER_ADMIN_ID")

if not BOT_TOKEN:
    raise SystemExit("Не найден BOT_TOKEN. Проверьте файл .env")

dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: Message) -> None:
    user_id = message.from_user.id
    is_super = str(user_id) == str(SUPER_ADMIN_ID)
    role = "суперадмин" if is_super else "обычный пользователь"
    await message.answer(
        f"Бот работает! ✅\n"
        f"Ваш Telegram ID: {user_id}\n"
        f"Роль: {role}"
    )


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    print("Бот запущен. Остановить: Ctrl+C")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
