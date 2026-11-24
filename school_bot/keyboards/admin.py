from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def admin_menu_kb(is_super: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="➕ Добавить замену", callback_data="adm:sub")
    b.button(text="📋 Замены на дату", callback_data="adm:sublist")
    b.button(text="🚫 Неучебные дни", callback_data="adm:nsd")
    b.button(text="✏️ Правка расписания", callback_data="adm:base")
    b.button(text="📨 Обращения", callback_data="adm:support")
    b.button(text="📊 Статистика", callback_data="adm:stats")
    sizes = [2, 2, 2]
    if is_super:
        b.button(text="👥 Админы", callback_data="adm:admins")
        b.button(text="📜 Журнал", callback_data="adm:journal")
        sizes.append(2)
    b.button(text="⬅️ В меню пользователя", callback_data="m:menu")
    sizes.append(1)
    b.adjust(*sizes)
    return b.as_markup()


def back_admin_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    return b.as_markup()


def admins_kb(admins: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """admins — список пар (id, подпись)."""
    b = InlineKeyboardBuilder()
    b.button(text="➕ Добавить админа", callback_data="adm:aadd")
    for admin_id, label in admins:
        b.button(text=f"🗑 {label}", callback_data=f"adm:adel:{admin_id}")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def confirm_remove_admin_kb(admin_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Да, удалить", callback_data=f"adm:adely:{admin_id}")
    b.button(text="Отмена", callback_data="adm:admins")
    b.adjust(1)
    return b.as_markup()


def cancel_kb(callback_data: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="❌ Отмена", callback_data=callback_data)
    return b.as_markup()


# ---------- Мастер замены ----------

WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def _sizes(count: int, per_row: int, tail: int) -> list[int]:
    rows = [per_row] * (count // per_row)
    if count % per_row:
        rows.append(count % per_row)
    return rows + [1] * tail


def date_pick_kb(dates) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for d in dates:
        b.button(text=f"{d:%d.%m} {WEEKDAYS[d.isoweekday() - 1]}",
                 callback_data=f"adm:w:d:{d.isoformat()}")
    b.button(text="✏️ Другая дата", callback_data="adm:w:dx")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(dates), 3, 2))
    return b.as_markup()


def class_pick_kb(classes) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for c in classes:
        b.button(text=c["name"], callback_data=f"adm:w:c:{c['id']}")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(classes), 4, 1))
    return b.as_markup()


def lesson_pick_kb(lessons, marked: set) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for l in lessons:
        label = f"{'⚠️ ' if l['id'] in marked else ''}{l['lesson_no']}. {l['subject']}"
        if l["group_codes"]:
            label += f" [{l['group_codes']}]"
        if l["teacher"]:
            label += f" — {l['teacher']}"
        b.button(text=label, callback_data=f"adm:w:l:{l['id']}")
    b.button(text="➕ Добавить новый урок", callback_data="adm:w:l:new")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def kind_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🚫 Отменить урок", callback_data="adm:w:k:cancel")
    b.button(text="🔁 Заменить (учитель, предмет, кабинет)",
             callback_data="adm:w:k:change")
    b.button(text="📖 Самоподготовка", callback_data="adm:w:k:self_study")
    b.button(text="📅 Перенести на другой урок", callback_data="adm:w:k:move")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def teacher_pick_kb(teachers, skippable: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for t in teachers:
        b.button(text=t["full_name"], callback_data=f"adm:w:t:{t['id']}")
    tail = 1
    if skippable:
        b.button(text="⏭ Пропустить", callback_data="adm:w:t:skip")
        tail += 1
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(teachers), 2, tail))
    return b.as_markup()


def subject_pick_kb(subjects, skippable: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for s in subjects:
        b.button(text=s["name"], callback_data=f"adm:w:s:{s['id']}")
    b.button(text="✏️ Ввести другое название", callback_data="adm:w:s:new")
    tail = 2
    if skippable:
        b.button(text="⏭ Пропустить", callback_data="adm:w:s:skip")
        tail += 1
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(subjects), 2, tail))
    return b.as_markup()


def numbers_kb(numbers) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for n in numbers:
        b.button(text=str(n), callback_data=f"adm:w:n:{n}")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(numbers), 4, 1))
    return b.as_markup()


def groups_kb(options, selected: set) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for group_id, title in options:
        mark = "✅ " if group_id in selected else ""
        b.button(text=f"{mark}{title}", callback_data=f"adm:w:g:{group_id}")
    b.button(text="➡️ Готово", callback_data="adm:w:g:done")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(*_sizes(len(options), 2, 2))
    return b.as_markup()


def skip_kb(callback_data: str, text: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=text, callback_data=callback_data)
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def preview_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Сохранить и уведомить", callback_data="adm:w:ok:1")
    b.button(text="💾 Сохранить без уведомления", callback_data="adm:w:ok:0")
    b.button(text="❌ Отмена", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def after_save_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="➕ Ещё замена", callback_data="adm:sub")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


# ---------- Список и правка замен ----------

def list_date_kb(dates) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for d in dates:
        b.button(text=f"{d:%d.%m} {WEEKDAYS[d.isoweekday() - 1]}",
                 callback_data=f"adm:l:d:{d.isoformat()}")
    b.button(text="✏️ Другая дата", callback_data="adm:l:dx")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(*_sizes(len(dates), 3, 2))
    return b.as_markup()


def subs_list_kb(items) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for sub_id, label in items:
        b.button(text=label, callback_data=f"adm:l:v:{sub_id}")
    b.button(text="➕ Добавить замену", callback_data="adm:sub")
    b.button(text="📅 Другая дата", callback_data="adm:sublist")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def sub_detail_kb(sub_id: int, date_iso: str, fields) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if "comment" in fields:
        b.button(text="💬 Комментарий", callback_data=f"adm:l:ec:{sub_id}")
    if "room" in fields:
        b.button(text="🚪 Кабинет", callback_data=f"adm:l:er:{sub_id}")
    if "teacher" in fields:
        b.button(text="🧑‍🏫 Учитель", callback_data=f"adm:l:et:{sub_id}")
    b.button(text="🗑 Удалить", callback_data=f"adm:l:dl:{sub_id}")
    b.button(text="⬅️ К списку", callback_data=f"adm:l:d:{date_iso}")
    b.adjust(1)
    return b.as_markup()


def confirm_delete_sub_kb(sub_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🗑 Удалить и уведомить",
             callback_data=f"adm:l:dy:{sub_id}:1")
    b.button(text="🗑 Удалить без уведомления",
             callback_data=f"adm:l:dy:{sub_id}:0")
    b.button(text="Отмена", callback_data=f"adm:l:v:{sub_id}")
    b.adjust(1)
    return b.as_markup()


def list_teacher_kb(teachers, sub_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for t in teachers:
        b.button(text=t["full_name"],
                 callback_data=f"adm:l:tp:{sub_id}:{t['id']}")
    b.button(text="🚫 Убрать учителя", callback_data=f"adm:l:tp:{sub_id}:0")
    b.button(text="Отмена", callback_data=f"adm:l:v:{sub_id}")
    b.adjust(*_sizes(len(teachers), 2, 2))
    return b.as_markup()


def after_edit_kb(sub_id: int, date_iso: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="📨 Уведомить об изменении",
             callback_data=f"adm:l:nt:{sub_id}")
    b.button(text="🔎 Открыть замену", callback_data=f"adm:l:v:{sub_id}")
    b.button(text="⬅️ К списку", callback_data=f"adm:l:d:{date_iso}")
    b.adjust(1)
    return b.as_markup()


# ---------- Неучебные дни ----------

def nsd_list_kb(items) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for nsd_id, label in items:
        b.button(text=label, callback_data=f"adm:n:v:{nsd_id}")
    b.button(text="➕ Добавить", callback_data="adm:n:new")
    b.button(text="⬅️ В админ-панель", callback_data="adm:menu")
    b.adjust(1)
    return b.as_markup()


def nsd_reason_kb(reasons) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for index, reason in enumerate(reasons):
        b.button(text=reason, callback_data=f"adm:n:r:{index}")
    b.button(text="✏️ Другая причина", callback_data="adm:n:r:other")
    b.button(text="❌ Отмена", callback_data="adm:nsd")
    b.adjust(*_sizes(len(reasons), 2, 2))
    return b.as_markup()


def nsd_to_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="Только один день", callback_data="adm:n:to1")
    b.button(text="❌ Отмена", callback_data="adm:nsd")
    b.adjust(1)
    return b.as_markup()


def nsd_scope_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🏫 Вся школа", callback_data="adm:n:s:all")
    b.button(text="🏷 Один класс", callback_data="adm:n:s:cls")
    b.button(text="❌ Отмена", callback_data="adm:nsd")
    b.adjust(1)
    return b.as_markup()


def nsd_class_kb(classes) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for c in classes:
        b.button(text=c["name"], callback_data=f"adm:n:c:{c['id']}")
    b.button(text="❌ Отмена", callback_data="adm:nsd")
    b.adjust(*_sizes(len(classes), 4, 1))
    return b.as_markup()


def nsd_preview_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Сохранить и уведомить", callback_data="adm:n:ok:1")
    b.button(text="💾 Сохранить без уведомления", callback_data="adm:n:ok:0")
    b.button(text="❌ Отмена", callback_data="adm:nsd")
    b.adjust(1)
    return b.as_markup()


def nsd_detail_kb(nsd_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🗑 Удалить", callback_data=f"adm:n:dl:{nsd_id}")
    b.button(text="⬅️ К списку", callback_data="adm:nsd")
    b.adjust(1)
    return b.as_markup()


def nsd_confirm_delete_kb(nsd_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Да, удалить", callback_data=f"adm:n:dy:{nsd_id}")
    b.button(text="Отмена", callback_data=f"adm:n:v:{nsd_id}")
    b.adjust(1)
    return b.as_markup()
