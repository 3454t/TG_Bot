from datetime import date

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.schedule import DAY_SHORT


def _grid(builder: InlineKeyboardBuilder, count: int, per_row: int,
          extra_rows: int = 0) -> None:
    """Раскладывает count кнопок по per_row в ряд, затем extra_rows
    одиночных кнопок."""
    sizes = [per_row] * (count // per_row)
    if count % per_row:
        sizes.append(count % per_row)
    sizes += [1] * extra_rows
    if sizes:
        builder.adjust(*sizes)


def main_menu_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="📅 Сегодня", callback_data="m:today")
    b.button(text="➡️ Завтра", callback_data="m:tomorrow")
    b.button(text="🗓 Неделя", callback_data="m:week")
    b.button(text="🔎 Выбрать дату", callback_data="m:date")
    b.button(text="⚠️ Замены", callback_data="m:subs")
    b.button(text="🧑‍🏫 Расписание учителя", callback_data="m:teacher")
    b.button(text="🏫 Вся школа", callback_data="m:school")
    b.button(text="👤 Профиль", callback_data="m:profile")
    b.adjust(2, 2, 1, 2, 1)
    return b.as_markup()


def back_menu_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ В меню", callback_data="m:menu")
    return b.as_markup()


def role_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🎒 Ученик", callback_data="role:student")
    b.button(text="👪 Родитель", callback_data="role:parent")
    b.button(text="🧑‍🏫 Учитель", callback_data="role:teacher")
    b.adjust(1)
    return b.as_markup()


def classes_kb(classes) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for c in classes:
        b.button(text=c["name"], callback_data=f"cls:{c['id']}")
    b.button(text="❌ Отмена", callback_data="reg:cancel")
    _grid(b, len(classes), 3, 1)
    return b.as_markup()


def teachers_kb(teachers, prefix: str, back_text: str,
                back_cb: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for t in teachers:
        b.button(text=t["full_name"], callback_data=f"{prefix}:{t['id']}")
    b.button(text=back_text, callback_data=back_cb)
    _grid(b, len(teachers), 2, 1)
    return b.as_markup()


def dim_kb(groups: list[dict], single: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if single:
        b.button(text="✅ Да", callback_data=f"dim:{groups[0]['id']}")
        b.button(text="Нет", callback_data="dim:0")
    else:
        for g in groups:
            b.button(text=g["title"], callback_data=f"dim:{g['id']}")
    b.button(text="❌ Отмена", callback_data="reg:cancel")
    b.adjust(1)
    return b.as_markup()


def parallel_kb(teachers: list, selected: set) -> InlineKeyboardMarkup:
    """teachers — список пар [id, имя]."""
    b = InlineKeyboardBuilder()
    for teacher_id, name in teachers:
        mark = "✅" if teacher_id in selected else "⬜"
        b.button(text=f"{mark} {name}", callback_data=f"par:{teacher_id}")
    b.button(text="Готово ➡️", callback_data="par:done")
    b.adjust(1)
    return b.as_markup()


def yes_no_kb(prefix: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Да", callback_data=f"{prefix}:yes")
    b.button(text="Нет", callback_data=f"{prefix}:no")
    b.adjust(2)
    return b.as_markup()


def school_days_kb(dates: list[date], today: date) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for d in dates:
        label = f"{DAY_SHORT[d.isoweekday()]} {d:%d.%m}"
        if d == today:
            label += " (сегодня)"
        b.button(text=label, callback_data=f"sd:{d.isoformat()}:0")
    b.button(text="⬅️ В меню", callback_data="m:menu")
    b.adjust(1)
    return b.as_markup()


def school_nav_kb(iso: str, page: int, total: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    nav = 0
    if page > 0:
        b.button(text="◀️ Назад", callback_data=f"sd:{iso}:{page - 1}")
        nav += 1
    if page < total - 1:
        b.button(text="Вперёд ▶️", callback_data=f"sd:{iso}:{page + 1}")
        nav += 1
    b.button(text="📅 Другой день", callback_data="m:school")
    b.button(text="⬅️ В меню", callback_data="m:menu")
    sizes = ([nav] if nav else []) + [1, 1]
    b.adjust(*sizes)
    return b.as_markup()


def teacher_actions_kb(teacher_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="📅 Сегодня", callback_data=f"td:{teacher_id}:today")
    b.button(text="➡️ Завтра", callback_data=f"td:{teacher_id}:tomorrow")
    b.button(text="🗓 Неделя", callback_data=f"td:{teacher_id}:week")
    b.button(text="⬅️ Другой учитель", callback_data="m:teacher")
    b.button(text="🏠 В меню", callback_data="m:menu")
    b.adjust(3, 1, 1)
    return b.as_markup()


def profile_kb(user, can_add: bool, has_subs: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    notif = "🔔 Уведомления: включены" if user["notifications_on"] \
        else "🔕 Уведомления: выключены"
    digest = "🌙 Вечерняя сводка: включена" if user["evening_digest_on"] \
        else "🌙 Вечерняя сводка: выключена"
    b.button(text=notif, callback_data="pf:notif")
    b.button(text=digest, callback_data="pf:digest")
    if can_add:
        b.button(text="➕ Добавить ребёнка / класс", callback_data="pf:add")
    if has_subs:
        b.button(text="🗑 Удалить класс", callback_data="pf:del")
    b.button(text="🔄 Сменить роль / класс", callback_data="pf:reset")
    b.button(text="✉️ Написать администрации", callback_data="pf:support")
    b.button(text="⬅️ В меню", callback_data="m:menu")
    b.adjust(1)
    return b.as_markup()


def delete_subs_kb(subs: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for s in subs:
        codes = [c for c in s["group_codes"] if c]
        label = s["class_name"] + (f" ({', '.join(codes)})" if codes else "")
        b.button(text=f"🗑 {label}", callback_data=f"pf:delone:{s['id']}")
    b.button(text="⬅️ Назад в профиль", callback_data="pf:open")
    b.adjust(1)
    return b.as_markup()


def confirm_reset_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Да, начать заново", callback_data="pf:reset_yes")
    b.button(text="Отмена", callback_data="pf:open")
    b.adjust(1)
    return b.as_markup()
