import asyncio
import logging
from typing import List, Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    InputMediaPhoto,
)

from config import load_config
from database import (
    export_csv_bytes,
    get_summary_stats,
    init_db,
    insert_feedback,
    insert_photo,
)


MEAL_TYPES = ["Завтрак", "Бизнес-ланч", "Ужин", "Банкет"]
LOW_RATING_THRESHOLD = 6


class Survey(StatesGroup):
    waiting_rating = State()
    waiting_meal = State()
    waiting_liked = State()
    waiting_improve = State()
    waiting_photos = State()


def rating_keyboard() -> InlineKeyboardMarkup:
    buttons: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for n in range(1, 11):
        row.append(InlineKeyboardButton(text=str(n), callback_data=f"rate:{n}"))
        if len(row) == 5:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def meal_keyboard() -> InlineKeyboardMarkup:
    buttons: List[List[InlineKeyboardButton]] = []
    for meal in MEAL_TYPES:
        buttons.append([InlineKeyboardButton(text=meal, callback_data=f"meal:{meal}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def skip_keyboard(text: str = "Пропустить") -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=text)]], resize_keyboard=True, one_time_keyboard=True)


def photos_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="Готово"), KeyboardButton(text="Пропустить")]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


router = Router()


@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Добро пожаловать в ресторан Олимп! Пожалуйста, оцените ваш визит по шкале 1–10:",
        reply_markup=rating_keyboard(),
    )
    await state.set_state(Survey.waiting_rating)


@router.callback_query(F.data.startswith("rate:"), Survey.waiting_rating)
async def on_rate(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        rating = int(callback.data.split(":", 1)[1])
    except Exception:
        await callback.answer("Некорректная оценка", show_alert=True)
        return
    await state.update_data(rating=rating)
    await callback.message.edit_text("Спасибо! Что вы ели?", reply_markup=meal_keyboard())
    await state.set_state(Survey.waiting_meal)


@router.callback_query(F.data.startswith("meal:"), Survey.waiting_meal)
async def on_meal(callback: CallbackQuery, state: FSMContext) -> None:
    meal = callback.data.split(":", 1)[1]
    if meal not in MEAL_TYPES:
        await callback.answer("Выберите из списка", show_alert=True)
        return
    await state.update_data(meal=meal)
    await callback.message.answer(
        "Что понравилось? (необязательно)\nВы можете написать текст или нажать 'Пропустить'",
        reply_markup=skip_keyboard(),
    )
    await state.set_state(Survey.waiting_liked)


@router.message(Survey.waiting_liked, F.text.in_({"Пропустить", "пропустить"}))
async def skip_liked(message: Message, state: FSMContext) -> None:
    await state.update_data(liked=None)
    await message.answer(
        "Что можно улучшить? (необязательно)\nНапишите текст или нажмите 'Пропустить'",
        reply_markup=skip_keyboard(),
    )
    await state.set_state(Survey.waiting_improve)


@router.message(Survey.waiting_liked)
async def got_liked(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    await state.update_data(liked=text or None)
    await message.answer(
        "Что можно улучшить? (необязательно)\nНапишите текст или нажмите 'Пропустить'",
        reply_markup=skip_keyboard(),
    )
    await state.set_state(Survey.waiting_improve)


@router.message(Survey.waiting_improve, F.text.in_({"Пропустить", "пропустить"}))
async def skip_improve(message: Message, state: FSMContext) -> None:
    await state.update_data(improve=None)
    await message.answer(
        "Пришлите до 3 фото (по желанию). Когда закончите — нажмите 'Готово' или 'Пропустить'.",
        reply_markup=photos_keyboard(),
    )
    await state.set_state(Survey.waiting_photos)


@router.message(Survey.waiting_improve)
async def got_improve(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    await state.update_data(improve=text or None)
    await message.answer(
        "Пришлите до 3 фото (по желанию). Когда закончите — нажмите 'Готово' или 'Пропустить'.",
        reply_markup=photos_keyboard(),
    )
    await state.set_state(Survey.waiting_photos)


async def _finish_and_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    config = load_config()

    user = message.from_user
    user_id = user.id if user else 0
    username = user.username if user else None
    full_name = ((user.full_name) if user else None) or None

    feedback_id = await insert_feedback(
        db_path=config.database_path,
        user_id=user_id,
        username=username,
        full_name=full_name,
        rating=int(data.get("rating")),
        meal_type=str(data.get("meal")),
        liked=data.get("liked"),
        improve=data.get("improve"),
    )

    photos: List[str] = data.get("photos") or []
    for fid in photos[:3]:
        await insert_photo(config.database_path, feedback_id, fid)

    await message.answer("Спасибо за отзыв! Будем рады видеть вас снова.", reply_markup=ReplyKeyboardRemove())

    rating_val = int(data.get("rating", 0))
    if rating_val <= LOW_RATING_THRESHOLD:
        await send_low_rating_alert(
            chat_id_override=config.admin_alert_chat_id,
            rating=rating_val,
            meal=str(data.get("meal")),
            liked=data.get("liked"),
            improve=data.get("improve"),
            photos=photos,
            user_id=user_id,
            username=username,
            full_name=full_name,
        )

    await state.clear()


@router.message(Survey.waiting_photos, F.text.in_({"Готово", "пропустить", "Пропустить", "готово"}))
async def finish_photos(message: Message, state: FSMContext) -> None:
    await _finish_and_save(message, state)


@router.message(Survey.waiting_photos, F.photo)
async def on_photo(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    photos: List[str] = list(data.get("photos") or [])
    if len(photos) >= 3:
        await message.answer("Вы уже добавили 3 фото. Нажмите 'Готово' для завершения.")
        return
    file_id = message.photo[-1].file_id
    photos.append(file_id)
    await state.update_data(photos=photos)
    if len(photos) < 3:
        await message.answer(f"Фото добавлено ({len(photos)}/3). Можно добавить ещё или нажать 'Готово'.")
    else:
        await message.answer("Добавлено 3 фото. Завершаю…")
        await _finish_and_save(message, state)


async def send_low_rating_alert(
    chat_id_override: Optional[int],
    rating: int,
    meal: str,
    liked: Optional[str],
    improve: Optional[str],
    photos: List[str],
    user_id: int,
    username: Optional[str],
    full_name: Optional[str],
) -> None:
    config = load_config()
    bot = Bot(config.bot_token, parse_mode=ParseMode.HTML)

    if not config.bot_token:
        return

    caption = (
        f"⚠️ Низкая оценка: <b>{rating}</b>\n"
        f"🍽️ Приём пищи: {meal}\n"
        f"🙂 Понравилось: {liked or '—'}\n"
        f"🛠 Улучшить: {improve or '—'}\n"
        f"👤 Пользователь: {full_name or '—'} (@{username}) id={user_id}"
    )

    targets: List[int] = []
    if chat_id_override is not None:
        targets = [chat_id_override]
    else:
        targets = config.admin_ids

    for chat_id in targets:
        try:
            if photos:
                if len(photos) == 1:
                    await bot.send_photo(chat_id=chat_id, photo=photos[0], caption=caption)
                else:
                    media = []
                    for i, fid in enumerate(photos[:10]):
                        if i == 0:
                            media.append(InputMediaPhoto(media=fid, caption=caption))
                        else:
                            media.append(InputMediaPhoto(media=fid))
                    await bot.send_media_group(chat_id=chat_id, media=media)
            else:
                await bot.send_message(chat_id=chat_id, text=caption)
        except Exception as e:
            logging.exception("Failed to send alert: %s", e)

    await bot.session.close()


admin_router = Router()


def _is_admin(user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    cfg = load_config()
    return user_id in cfg.admin_ids


@admin_router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if not _is_admin(message.from_user.id if message.from_user else None):
        return
    cfg = load_config()
    total, avg, per_meal = await get_summary_stats(cfg.database_path)
    lines = [
        f"Всего отзывов: {total}",
        f"Средняя оценка: {avg:.2f}" if avg is not None else "Средняя оценка: —",
        "По приёмам пищи:",
    ]
    for meal, count, a in per_meal:
        avg_str = f"{a:.2f}" if a is not None else "—"
        lines.append(f"- {meal}: {count} (ср. {avg_str})")
    await message.answer("\n".join(lines))


@admin_router.message(Command("export"))
async def cmd_export(message: Message) -> None:
    if not _is_admin(message.from_user.id if message.from_user else None):
        return
    cfg = load_config()
    data = await export_csv_bytes(cfg.database_path)
    await message.answer_document(
        document=BufferedInputFile(data, filename="olimp_feedbacks.csv"),
        caption="Экспорт отзывов",
    )


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()

    if not config.bot_token:
        logging.error("BOT_TOKEN не задан. Укажите его в окружении или .env")
        return

    await init_db(config.database_path)

    bot = Bot(token=config.bot_token, parse_mode=ParseMode.HTML)
    dp = Dispatcher(storage=MemoryStorage())

    dp.include_router(router)
    dp.include_router(admin_router)

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Starting polling…")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass