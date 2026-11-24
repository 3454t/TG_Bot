import asyncio

from database.repo import session


async def main() -> None:
    answer = input("Удалить ВСЕХ пользователей, замены и журналы? Введите yes: ")
    if answer.strip() != "yes":
        print("Отменено")
        return
    async with session() as db:
        for table in ("notifications_log", "substitutions", "non_school_days",
                      "support_messages", "action_log", "users", "admins"):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()
    print("Готово: тестовые данные удалены")


asyncio.run(main())
