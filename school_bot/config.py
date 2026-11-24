import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
_super_admin = os.getenv("SUPER_ADMIN_ID", "").strip()
TIMEZONE_NAME = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"

if not BOT_TOKEN:
    raise SystemExit("В файле .env не задан BOT_TOKEN")
if not _super_admin.isdigit():
    raise SystemExit("В файле .env SUPER_ADMIN_ID должен быть числом")

SUPER_ADMIN_ID = int(_super_admin)
TIMEZONE = ZoneInfo(TIMEZONE_NAME)

MAX_CHILDREN = 5
LOG_DIR = BASE_DIR / "logs"
