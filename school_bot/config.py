import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
_super_admin = os.getenv("SUPER_ADMIN_ID", "").strip()
_super_admins = os.getenv("SUPER_ADMIN_IDS", "").strip()
TIMEZONE_NAME = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"

if not BOT_TOKEN:
    raise SystemExit("В файле .env не задан BOT_TOKEN")


def parse_super_admin_ids(value: str) -> list[int]:
    if not value:
        return []
    parts = value.split(",")
    if any(not part.strip().isascii() or not part.strip().isdigit()
           or int(part.strip()) <= 0 for part in parts):
        raise SystemExit(
            "В .env SUPER_ADMIN_ID и SUPER_ADMIN_IDS должны содержать "
            "положительные числовые Telegram ID, разделённые запятыми")
    return [int(part.strip()) for part in parts]


_legacy_ids = parse_super_admin_ids(_super_admin)
if len(_legacy_ids) > 1:
    raise SystemExit("Для нескольких ID используйте SUPER_ADMIN_IDS")
_configured_ids = list(dict.fromkeys(
    _legacy_ids + parse_super_admin_ids(_super_admins)))
if not _configured_ids:
    raise SystemExit("В .env задайте SUPER_ADMIN_IDS или SUPER_ADMIN_ID")

SUPER_ADMIN_IDS = frozenset(_configured_ids)
# Compatibility for maintenance scripts that still need a single actor ID.
SUPER_ADMIN_ID = _configured_ids[0]
TIMEZONE = ZoneInfo(TIMEZONE_NAME)

MAX_CHILDREN = 5
LOG_DIR = BASE_DIR / "logs"
