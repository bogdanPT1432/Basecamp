import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database import async_session
from models import GearItem, RentalRequest, User

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("basecamp.tg_bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_CHAT_ID_RAW = os.getenv("ADMIN_CHAT_ID", "").strip()
ADMIN_CHAT_ID: int | None = int(ADMIN_CHAT_ID_RAW) if ADMIN_CHAT_ID_RAW.isdigit() else None

bot: Bot | None = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
router = Router()
dp = Dispatcher()
_router_included = False

BTN_CATALOG = "⛺ Каталог спорядження"
BTN_REQUESTS = "📋 Мої заявки"
BTN_LINK = "🔗 Прив'язати акаунт"
BTN_HELP = "ℹ️ Про сервіс"


def main_hotbar() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_CATALOG), KeyboardButton(text=BTN_REQUESTS)],
            [KeyboardButton(text=BTN_LINK), KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Оберіть дію або введіть 6-символьний код...",
    )


def catalog_nav_keyboard(index: int, total: int, gear_id: int) -> InlineKeyboardMarkup:
    prev_idx = (index - 1) % total
    next_idx = (index + 1) % total
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⬅️ Назад", callback_data=f"gear_nav:{prev_idx}"),
                InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"),
                InlineKeyboardButton(text="Вперед ➡️", callback_data=f"gear_nav:{next_idx}"),
            ],
            [
                InlineKeyboardButton(
                    text="🏕 Орендувати на сайті",
                    url=f"http://127.0.0.1:8010/rent/{gear_id}",
                )
            ],
        ]
    )


async def _format_gear_card(index: int) -> tuple[str | None, InlineKeyboardMarkup | None]:
    async with async_session() as session:
        result = await session.execute(select(GearItem).order_by(GearItem.id))
        items = list(result.scalars().all())

    if not items:
        return "У каталозі поки немає доступного спорядження.", None

    safe_idx = index % len(items)
    item = items[safe_idx]
    price = getattr(item, "price_per_day", None)
    category = getattr(item, "category", None)
    description = (
        getattr(item, "description", None)
        or "Надійне туристичне спорядження для походів і кемпінгу."
    )

    lines = [f"⛺ <b>{item.name}</b>"]
    if category:
        lines.append(f"Категорія: <i>{category}</i>")
    if price is not None:
        lines.append(f"Ціна: <b>{price} грн / доба</b>")
    lines.append(f"\n{description}")

    return "\n".join(lines), catalog_nav_keyboard(safe_idx, len(items), item.id)


@router.message(CommandStart())
async def cmd_start(message: types.Message) -> None:
    await message.answer(
        "Вітаю у <b>BaseCamp</b> — боті сервісу прокату туристичного та кемпінгового спорядження!\n\n"
        "Скористайся панеллю кнопок внизу екрана або надішли сюди <b>6-символьний код</b> "
        "зі свого профілю на сайті, щоб прив'язати Telegram і отримувати сповіщення про заявки.",
        reply_markup=main_hotbar(),
        parse_mode="HTML",
    )


@router.message(Command("id"))
async def cmd_id(message: types.Message) -> None:
    await message.answer(
        f"Ваш Chat ID: <code>{message.chat.id}</code>",
        reply_markup=main_hotbar(),
        parse_mode="HTML",
    )


@router.message(F.text == BTN_CATALOG)
async def hotbar_catalog(message: types.Message) -> None:
    text, kb = await _format_gear_card(0)
    await message.answer(
        text or "Каталог порожній.",
        reply_markup=kb or main_hotbar(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("gear_nav:"))
async def cb_gear_nav(callback: types.CallbackQuery) -> None:
    if not callback.data:
        await callback.answer()
        return
    raw_idx = callback.data.split(":", 1)[1]
    if not raw_idx.isdigit():
        await callback.answer()
        return

    text, kb = await _format_gear_card(int(raw_idx))
    if text and kb and callback.message and isinstance(callback.message, types.Message):
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    await callback.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(callback: types.CallbackQuery) -> None:
    await callback.answer()


@router.message(F.text == BTN_REQUESTS)
async def hotbar_requests(message: types.Message) -> None:
    chat_id_str = str(message.chat.id)
    async with async_session() as session:
        user_res = await session.execute(
            select(User).where(User.telegram_chat_id == chat_id_str)
        )
        user = user_res.scalar_one_or_none()
        if user is None:
            await message.answer(
                "Цей Telegram ще не прив'язано до акаунта на сайті.\n"
                "Натисни <b>«🔗 Прив'язати акаунт»</b> або просто надішли сюди свій 6-символьний код із профілю.",
                reply_markup=main_hotbar(),
                parse_mode="HTML",
            )
            return

        req_res = await session.execute(
            select(RentalRequest)
            .where(RentalRequest.user_id == user.id)
            .options(selectinload(RentalRequest.ticket))
            .order_by(RentalRequest.id.desc())
            .limit(5)
        )
        requests_list = list(req_res.scalars().all())

    if not requests_list:
        await message.answer(
            "У вас поки немає створених заявок на оренду.",
            reply_markup=main_hotbar(),
        )
        return

    lines = ["📋 <b>Ваші останні заявки:</b>\n"]
    for req in requests_list:
        req_code = getattr(req, "request_number", None) or f"#{req.id}"
        status = getattr(req, "status", "в обробці")
        total = getattr(req, "total_price", None)
        line = f"• <b>{req_code}</b> — статус: <code>{status}</code>"
        if total is not None:
            line += f" ({total} грн)"
        if req.ticket:
            line += f" | талон №<code>{req.ticket.id}</code>"
        lines.append(line)

    await message.answer("\n".join(lines), reply_markup=main_hotbar(), parse_mode="HTML")


@router.message(F.text == BTN_LINK)
async def hotbar_link(message: types.Message) -> None:
    await message.answer(
        "🔗 <b>Як прив'язати акаунт BaseCamp:</b>\n"
        "1. Зареєструйся або увійди на сайті.\n"
        "2. Відкрий свій профіль і скопіюй 6-символьний код прив'язки.\n"
        "3. Надішли цей код сюди одним повідомленням.",
        reply_markup=main_hotbar(),
        parse_mode="HTML",
    )


@router.message(F.text == BTN_HELP)
async def hotbar_help(message: types.Message) -> None:
    await message.answer(
        "ℹ️ <b>BaseCamp — Прокат туристичного спорядження</b>\n"
        "Бронюйте намети, спальники, пальники та інше спорядження на сайті, "
        "а в цьому боті ви можете гортати каталог, перевіряти заявки та отримувати миттєві сповіщення "
        "про зміну статусу, відповіді адміністратора та видані талони.",
        reply_markup=main_hotbar(),
        parse_mode="HTML",
    )


@router.message()
async def link_by_code(message: types.Message) -> None:
    if not message.text:
        return

    code = message.text.strip().upper()
    if len(code) != 6 or not code.isalnum():
        await message.answer(
            "Надішли 6-символьний код прив'язки з профілю на сайті або скористайся кнопками внизу.",
            reply_markup=main_hotbar(),
        )
        return

    async with async_session() as session:
        result = await session.execute(select(User).where(User.telegram_link_code == code))
        user = result.scalar_one_or_none()

        if user is None:
            await message.answer(
                "Код не знайдено або вже використаний. Перевір код у профілі на сайті.",
                reply_markup=main_hotbar(),
            )
            return

        existing_res = await session.execute(
            select(User).where(
                User.telegram_chat_id == str(message.chat.id),
                User.id != user.id,
            )
        )
        if existing_res.scalar_one_or_none() is not None:
            await message.answer(
                "Цей Telegram-акаунт уже прив'язаний до іншого профілю на сайті.",
                reply_markup=main_hotbar(),
            )
            return

        user.telegram_chat_id = str(message.chat.id)
        user.telegram_link_code = None
        await session.commit()

    await message.answer(
        "Акаунт успішно прив'язано до Telegram! Тепер сюди приходитимуть сповіщення щодо твоїх заявок.",
        reply_markup=main_hotbar(),
    )


async def send_msg(
    chat_id: int | str | None, text: str, parse_mode: str | None = None
) -> None:
    if bot is None or not chat_id:
        return
    try:
        resolved_chat_id = int(chat_id)
        await bot.send_message(chat_id=resolved_chat_id, text=text, parse_mode=parse_mode)
    except Exception as exc:
        logger.warning(
            "Не вдалося надіслати Telegram-повідомлення в chat_id=%s: %s", chat_id, exc
        )


async def send_telegram_notification(
    chat_id: int | str | None, text: str, parse_mode: str | None = None
) -> None:
    await send_msg(chat_id=chat_id, text=text, parse_mode=parse_mode)


async def notify_admin(text: str, parse_mode: str | None = None) -> None:
    if ADMIN_CHAT_ID is not None:
        await send_msg(chat_id=ADMIN_CHAT_ID, text=text, parse_mode=parse_mode)


async def start() -> None:
    global _router_included
    if bot is None:
        logger.error("BOT_TOKEN не знайдено у .env — бот не запущено.")
        return

    if not _router_included:
        dp.include_router(router)
        _router_included = True

    logger.info("Запускаю Telegram-бота BaseCamp...")
    await dp.start_polling(bot)


async def stop() -> None:
    if bot is not None:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(start())
    except KeyboardInterrupt:
        logger.info("Telegram-бота зупинено.")