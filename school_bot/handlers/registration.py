import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import MAX_CHILDREN
from database.repo import (add_subscription, create_teacher_link,
                           get_admin_ids, get_class, get_class_dimensions,
                           get_classes, get_subscriptions, get_teacher,
                           get_teachers, get_user, session, upsert_user)
from handlers.common import edit_or_send
from handlers.teacher_links import link_request_kb
from keyboards.user import (classes_kb, dim_kb, main_menu_kb, parallel_kb,
                            role_kb, teachers_kb, yes_no_kb)
from services.schedule import find_parallel_subjects, sub_label

logger = logging.getLogger(__name__)
router = Router()

ROLE_TITLES = {"student": "ученик", "parent": "родитель", "teacher": "учитель"}

WELCOME = (
    "👋 Добро пожаловать в бот расписания школы №485!\n\n"
    "Здесь можно смотреть расписание, замены и получать уведомления.\n"
    "Для начала выберите, кто вы:"
)

DIM_QUESTIONS = {
    "profile": "Выберите ваш профиль (группу):",
    "pe": ("Выберите вашу группу (деление на мальчиков и девочек "
           "на физкультуре и информатике):"),
    "fr_tech": "Выберите вашу группу:",
}


class Reg(StatesGroup):
    wizard = State()


# ---------- Вспомогательные функции ----------

async def show_classes(target, text: str) -> None:
    async with session() as db:
        classes = await get_classes(db)
    await edit_or_send(target, text, classes_kb(classes))


def parallel_text(item: dict) -> str:
    return (
        f"Предмет «{html.escape(item['subject'])}» в вашем классе идёт "
        "у нескольких учителей одновременно.\n\n"
        "Отметьте учителей, у которых вы занимаетесь (можно несколько), "
        "и нажмите «Готово».\n"
        "Если не уверены, нажмите «Готово» без выбора: бот покажет все "
        "варианты."
    )


async def notify_admins_teacher(bot: Bot, admin_ids: list[int], user,
                                teacher_name: str) -> None:
    text = (
        "🧑‍🏫 <b>Новая заявка учителя</b>\n"
        f"Пользователь: {html.escape(user.full_name)}"
    )
    if user.username:
        text += f" (@{html.escape(user.username)})"
    text += (
        f"\nTelegram ID: <code>{user.id}</code>\n"
        f"Выбрал: <b>{html.escape(teacher_name)}</b>"
    )
    for admin_id in admin_ids:
        try:
            await bot.send_message(
                admin_id, text, reply_markup=link_request_kb(user.id))
        except TelegramAPIError as error:
            logger.warning(
                "Не удалось отправить заявку админу %s: %s", admin_id, error)


# ---------- Команды ----------

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    async with session() as db:
        user = await get_user(db, message.from_user.id)
    if user:
        await message.answer(
            "С возвращением! Выберите действие:", reply_markup=main_menu_kb())
    else:
        await message.answer(WELCOME, reply_markup=role_kb())


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    async with session() as db:
        user = await get_user(db, message.from_user.id)
    if user:
        await message.answer("Главное меню:", reply_markup=main_menu_kb())
    else:
        await message.answer(WELCOME, reply_markup=role_kb())


# ---------- Выбор роли ----------

@router.callback_query(F.data.startswith("role:"))
async def choose_role(callback: CallbackQuery, state: FSMContext) -> None:
    role = callback.data.split(":", 1)[1]
    if role not in ROLE_TITLES:
        await callback.answer("Неизвестная роль", show_alert=True)
        return
    async with session() as db:
        existing = await get_user(db, callback.from_user.id)
    if existing:
        await callback.answer(
            "Вы уже зарегистрированы. Изменить данные можно в «Профиле».",
            show_alert=True)
        return

    await callback.answer()
    await state.set_state(Reg.wizard)
    await state.set_data({"mode": "register", "role": role})

    if role == "teacher":
        async with session() as db:
            teachers = await get_teachers(db)
        await edit_or_send(
            callback, "Выберите свою фамилию из списка преподавателей:",
            teachers_kb(teachers, "tr", "❌ Отмена", "reg:cancel"))
    elif role == "parent":
        await show_classes(callback, "Выберите класс вашего ребёнка:")
    else:
        await show_classes(callback, "Выберите ваш класс:")


@router.callback_query(Reg.wizard, F.data.startswith("tr:"))
async def choose_teacher(callback: CallbackQuery, state: FSMContext,
                         bot: Bot) -> None:
    data = await state.get_data()
    if data.get("role") != "teacher":
        await callback.answer(
            "Сессия устарела. Нажмите /start", show_alert=True)
        return
    teacher_id = int(callback.data.split(":", 1)[1])
    user = callback.from_user

    async with session() as db:
        teacher = await get_teacher(db, teacher_id)
        if teacher is None:
            await callback.answer("Учитель не найден", show_alert=True)
            return
        await upsert_user(
            db, user.id, user.username, user.full_name, "teacher")
        await create_teacher_link(db, user.id, teacher_id)
        await db.commit()
        admin_ids = await get_admin_ids(db)

    await callback.answer()
    await notify_admins_teacher(bot, admin_ids, user, teacher["full_name"])

    await state.set_data({"mode": "add", "role": "teacher"})
    await edit_or_send(
        callback,
        f"✅ Заявка отправлена администратору: вы — "
        f"<b>{html.escape(teacher['full_name'])}</b>.\n"
        "Как только её подтвердят, вы начнёте видеть свои уроки.\n\n"
        "Есть ли у вас дети, которые учатся в этой школе? "
        "Можно добавить их классы, чтобы видеть и их расписание.",
        yes_no_kb("kids"),
    )


@router.callback_query(Reg.wizard, F.data.startswith("kids:"))
async def kids_answer(callback: CallbackQuery, state: FSMContext) -> None:
    answer = callback.data.split(":", 1)[1]
    await callback.answer()
    if answer == "yes":
        await show_classes(callback, "Выберите класс ребёнка:")
    else:
        await state.clear()
        await edit_or_send(
            callback, "Готово! Выберите действие:", main_menu_kb())


# ---------- Выбор класса и групп ----------

@router.callback_query(Reg.wizard, F.data.startswith("cls:"))
async def choose_class(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if "role" not in data:
        await callback.answer(
            "Сессия устарела. Нажмите /start", show_alert=True)
        return
    class_id = int(callback.data.split(":", 1)[1])
    async with session() as db:
        cls = await get_class(db, class_id)
        dims = await get_class_dimensions(db, class_id)
    if cls is None:
        await callback.answer("Класс не найден", show_alert=True)
        return

    await callback.answer()
    await state.update_data(
        class_id=cls["id"], class_name=cls["name"], dims=dims, dim_idx=0,
        group_ids=[], par=None, par_idx=0, teacher_ids=[], cur_selected=[])
    await ask_next(callback, state)


async def ask_next(target: CallbackQuery, state: FSMContext) -> None:
    """Определяет, какой вопрос задать следующим, или завершает."""
    data = await state.get_data()
    dims = data["dims"]
    idx = data["dim_idx"]

    if idx < len(dims):
        dim = dims[idx]
        groups = dim["groups"]
        single = len(groups) == 1
        if single:
            text = (f"Класс {data['class_name']}.\n\n"
                    f"Есть ли у вас занятия в группе «{groups[0]['title']}»?")
        else:
            question = DIM_QUESTIONS.get(dim["dimension"], "Выберите группу:")
            text = f"Класс {data['class_name']}.\n\n{question}"
        await edit_or_send(target, text, dim_kb(groups, single))
        return

    if data.get("par") is None:
        async with session() as db:
            parallel = await find_parallel_subjects(
                db, data["class_id"], set(data["group_ids"]))
        par = []
        for value in parallel.values():
            teachers = sorted(value["teachers"].items(), key=lambda x: x[1])
            par.append({
                "subject": value["subject"],
                "teachers": [[tid, name] for tid, name in teachers],
            })
        await state.update_data(par=par, par_idx=0, cur_selected=[])
        data = await state.get_data()

    par = data["par"]
    p_idx = data["par_idx"]
    if p_idx < len(par):
        item = par[p_idx]
        await edit_or_send(
            target, parallel_text(item),
            parallel_kb(item["teachers"], set(data["cur_selected"])))
        return

    await finish_wizard(target, state)


@router.callback_query(Reg.wizard, F.data.startswith("dim:"))
async def choose_dim(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if "dims" not in data:
        await callback.answer(
            "Сессия устарела. Нажмите /start", show_alert=True)
        return
    idx = data["dim_idx"]
    if idx >= len(data["dims"]):
        await callback.answer()
        return

    group_id = int(callback.data.split(":", 1)[1])
    groups = data["dims"][idx]["groups"]
    valid = {g["id"] for g in groups}
    if group_id == 0:
        if len(groups) != 1:
            await callback.answer("Выберите один из вариантов",
                                  show_alert=True)
            return
    elif group_id not in valid:
        await callback.answer("Кнопка устарела", show_alert=True)
        return

    group_ids = list(data["group_ids"])
    if group_id:
        group_ids.append(group_id)
    await state.update_data(group_ids=group_ids, dim_idx=idx + 1)
    await callback.answer()
    await ask_next(callback, state)


@router.callback_query(Reg.wizard, F.data.startswith("par:"))
async def choose_parallel(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    par = data.get("par")
    if par is None or data["par_idx"] >= len(par):
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    item = par[data["par_idx"]]
    arg = callback.data.split(":", 1)[1]
    selected = list(data["cur_selected"])

    if arg == "done":
        teacher_ids = list(data["teacher_ids"]) + selected
        await state.update_data(
            teacher_ids=teacher_ids, par_idx=data["par_idx"] + 1,
            cur_selected=[])
        await callback.answer()
        await ask_next(callback, state)
        return

    teacher_id = int(arg)
    if teacher_id not in {t[0] for t in item["teachers"]}:
        await callback.answer("Кнопка устарела", show_alert=True)
        return
    if teacher_id in selected:
        selected.remove(teacher_id)
    else:
        selected.append(teacher_id)
    await state.update_data(cur_selected=selected)
    await callback.answer()
    await edit_or_send(
        callback, parallel_text(item),
        parallel_kb(item["teachers"], set(selected)))


# ---------- Завершение ----------

async def finish_wizard(target: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    user = target.from_user
    role = data["role"]

    async with session() as db:
        if data["mode"] == "register":
            await upsert_user(
                db, user.id, user.username, user.full_name, role)
        await add_subscription(
            db, user.id, data["class_id"], data["group_ids"],
            data["teacher_ids"])
        await db.commit()
        subs = await get_subscriptions(db, user.id)

    saved = html.escape(sub_label(subs[-1]))
    count = len(subs)

    if role in ("parent", "teacher") and count < MAX_CHILDREN:
        await state.set_data({"mode": "add", "role": role})
        await edit_or_send(
            target,
            f"✅ Сохранено: <b>{saved}</b> (добавлено классов: {count}).\n\n"
            "Добавить ещё одного ребёнка?",
            yes_no_kb("more"),
        )
    else:
        await state.clear()
        await edit_or_send(
            target,
            f"✅ Сохранено: <b>{saved}</b>.\n\n"
            "Готово! Теперь можно смотреть расписание и замены.",
            main_menu_kb(),
        )


@router.callback_query(Reg.wizard, F.data.startswith("more:"))
async def more_children(callback: CallbackQuery, state: FSMContext) -> None:
    answer = callback.data.split(":", 1)[1]
    await callback.answer()
    if answer == "yes":
        await show_classes(callback, "Выберите класс следующего ребёнка:")
    else:
        await state.clear()
        await edit_or_send(
            callback, "Готово! Выберите действие:", main_menu_kb())


@router.callback_query(F.data == "reg:cancel")
async def cancel_registration(callback: CallbackQuery,
                              state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    async with session() as db:
        user = await get_user(db, callback.from_user.id)
    if user:
        await edit_or_send(callback, "Отменено.", main_menu_kb())
    else:
        await edit_or_send(callback, WELCOME, role_kb())


@router.callback_query(F.data.regexp(r"^(cls|dim|par|kids|more|tr):"))
async def stale_button(callback: CallbackQuery) -> None:
    await callback.answer(
        "Сессия устарела. Нажмите /start или откройте «Профиль».",
        show_alert=True)
