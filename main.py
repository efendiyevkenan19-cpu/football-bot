
"""Telegram football career bot (aiogram 3)."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

import db

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
TOKEN = ("9183035402:AAG27upw4Sbblc8nPXY4TUUK3LHWsBvoRRM")
BOT_OWNER_ID = 0

WEBAPP_URL = "https://efendiyevkenan19-cpu.github.io/football-app/"
SEED_PATH = BASE_DIR / "players_seed.csv"

GROUP_TYPES = {"group", "supergroup"}
POS_ICON = {"GK": "🧤", "DEF": "🛡", "MID": "⚙️", "FWD": "⚽"}

if not TOKEN:
    raise SystemExit(
        "Укажи токен в переменной окружения BOT_TOKEN."
    )

bot = Bot(TOKEN)
dp = Dispatcher()
BOT_ID = 0


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


async def member_status(chat_id: int, user_id: int):
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status
    except Exception:
        log.exception("Не удалось проверить статус участника")
        return None


async def is_admin(chat_id: int, user_id: int) -> bool:
    return await member_status(chat_id, user_id) in {
        "creator", "administrator"
    }


async def can_manage(chat_id: int, user_id: int) -> bool:
    return (
        user_id == BOT_OWNER_ID
        or await member_status(chat_id, user_id) == "creator"
    )


@dp.message(CommandStart())
async def cmd_start(message: Message):
    welcome = (
        "⚽ Футбольная карьера\n\n"
        "1) Добавь меня в группу\n"
        "2) Админ группы пишет /league, чтобы создать лигу\n"
        "3) /clubs — список клубов, /club Название — занять клуб\n"
        "4) /myclub — твой состав"
    )

    if message.chat.type == "private" and WEBAPP_URL:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="⚽ Открыть игру",
                web_app=WebAppInfo(url=WEBAPP_URL),
            )
        ]])
        await message.answer(welcome, reply_markup=keyboard)
    else:
        await message.answer(welcome)


@dp.message(Command("myid"))
async def cmd_myid(message: Message):
    await message.answer(
        f"Твой Telegram ID: {message.from_user.id}"
    )


@dp.message(Command("league"))
async def cmd_league(message: Message):
    if message.chat.type not in GROUP_TYPES:
        await message.answer(
            "Эту команду нужно писать в группе, куда добавлен бот."
        )
        return

    if not await is_admin(message.chat.id, message.from_user.id):
        await message.answer("Создать лигу может только админ группы.")
        return

    result = db.create_league(
        message.chat.id,
        message.chat.title or "",
        message.from_user.id,
    )

    replies = {
        "exists": "Лига в этой группе уже создана. Выбирай клуб: /clubs",
        "empty": "В базе пока нет игроков. Владелец бота должен загрузить CSV командой /import.",
        "ok": "🏆 Лига создана! Выбирайте клубы: /clubs",
    }

    await message.answer(replies[result])


def clubs_text_chunks(chat_id: int) -> list[str]:
    clubs = db.list_clubs(chat_id)

    league_order = [
        "Англия — Премьер-лига",
        "Испания — Ла Лига",
        "Италия — Серия А",
        "Германия — Бундеслига",
        "Франция — Лига 1",
    ]

    grouped = {name: [] for name in league_order}

    for club in clubs:
        grouped.setdefault(
            club["league"] or "Другие клубы", []
        ).append(club)

    lines = [
        "🏆 ВЫБОР КЛУБА — СЕЗОН 2026/27",
        "Напиши /club и название клуба, чтобы выбрать его.",
        "",
    ]

    for league in league_order + [
        name for name in grouped if name not in league_order
    ]:
        group = grouped.get(league, [])
        if not group:
            continue

        lines.append(f"{league} ({len(group)})")

        for club in group:
            if club["owner_id"] is None:
                lines.append(f"▫️ {club['name']} — свободен")
            else:
                owner = club["owner_name"] or "владелец не указан"
                lines.append(f"🔒 {club['name']} — {owner}")

        lines.append("")

    chunks: list[str] = []
    current = ""

    for line in lines:
        addition = line + "\n"

        if len(current) + len(addition) > 3500:
            if current.strip():
                chunks.append(current.rstrip())
            current = ""

        current += addition

    if current.strip():
        chunks.append(current.rstrip())

    return chunks


async def try_pick(message: Message, query: str):
    chat_id = message.chat.id

    if not db.get_league(chat_id):
        await message.answer(
            "Лиги ещё нет. Админ группы должен написать /league"
        )
        return

    found = db.find_clubs(chat_id, query)

    if not found:
        await message.answer(
            "Такого клуба нет. Список клубов: /clubs"
        )
        return

    if len(found) > 1:
        names = ", ".join(
            club["name"] for club in found[:8]
        )
        await message.answer(
            f"Подходит несколько клубов: {names}. Напиши название точнее."
        )
        return

    club = found[0]

    result = db.claim_club(
        chat_id,
        club["id"],
        message.from_user.id,
        message.from_user.full_name,
    )

    if result == "ok":
        await message.answer(
            f"✅ {club['name']} теперь твой клуб! Состав: /myclub"
        )

    elif result == "has_club":
        mine = db.user_club(chat_id, message.from_user.id)
        await message.answer(
            f"У тебя уже есть клуб: {mine['name'] if mine else 'клуб'}."
        )

    elif result == "taken":
        fresh = db.get_club(club["id"])
        owner = (
            fresh["owner_name"]
            if fresh and fresh["owner_name"]
            else "другой игрок"
        )
        await message.answer(
            f"Клуб {club['name']} уже занят ({owner}). Напиши другой."
        )

    else:
        await message.answer("Клуб не найден.")


@dp.message(Command("clubs"))
async def cmd_clubs(message: Message):
    if message.chat.type not in GROUP_TYPES:
        await message.answer(
            "Выбор клуба работает в группе с лигой."
        )
        return

    if not db.get_league(message.chat.id):
        await message.answer(
            "Лиги ещё нет. Админ группы должен написать /league"
        )
        return

    for chunk in clubs_text_chunks(message.chat.id):
        await message.answer(chunk)


@dp.message(Command("club"))
async def cmd_club(message: Message, command: CommandObject):
    if message.chat.type not in GROUP_TYPES:
        await message.answer(
            "Выбор клуба работает в группе с лигой."
        )
        return

    query = (command.args or "").strip()

    if not query:
        await message.answer(
            "Напиши название клуба, например: /club Барселона\n"
            "Список клубов: /clubs"
        )
        return

    await try_pick(message, query)


@dp.message(Command("myclub"))
async def cmd_myclub(message: Message):
    if message.chat.type not in GROUP_TYPES:
        await message.answer(
            "Эту команду пиши в группе с лигой."
        )
        return

    club = db.user_club(
        message.chat.id,
        message.from_user.id,
    )

    if not club:
        await message.answer(
            "У тебя ещё нет клуба. Выбери: /clubs"
        )
        return

    players = db.squad(club["id"])

    lines = [
        f"🏟 {club['name']}",
        f"💰 Бюджет: {money(club['budget'])}",
        f"👥 Игроков: {len(players)}",
        "",
    ]

    for player in players[:80]:
        lines.append(
            f"{player['id']}. "
            f"{POS_ICON.get(player['pos'], '')} "
            f"{player['name']} — {player['rating']} | "
            f"{player['age']} лет"
        )

    if len(players) > 80:
        lines.append(
            f"… и ещё {len(players) - 80} игроков"
        )

    await message.answer("\n".join(lines))


@dp.message(Command("setrating"))
async def cmd_setrating(
    message: Message,
    command: CommandObject,
):
    if message.chat.type not in GROUP_TYPES:
        await message.answer(
            "Эту команду пиши в группе с лигой."
        )
        return

    if not await can_manage(
        message.chat.id,
        message.from_user.id,
    ):
        await message.answer(
            "Менять рейтинги может только владелец группы или владелец бота."
        )
        return

    parts = (command.args or "").split()

    if len(parts) != 2 or not all(
        part.isdigit() for part in parts
    ):
        await message.answer(
            "Формат: /setrating <номер игрока> <рейтинг 1-99>\n"
            "Номер смотри в /myclub"
        )
        return

    player_id, rating = map(int, parts)

    if not 1 <= rating <= 99:
        await message.answer(
            "Рейтинг должен быть от 1 до 99."
        )
        return

    player = db.set_rating(
        message.chat.id,
        player_id,
        rating,
    )

    if not player:
        await message.answer(
            "Игрок с таким номером не найден в этой лиге."
        )
        return

    await message.answer(
        f"✅ {player['name']}: рейтинг теперь {player['rating']}"
    )


@dp.message(F.document, F.caption.startswith("/import"))
async def cmd_import(message: Message):
    if (
        message.chat.type != "private"
        or message.from_user.id != BOT_OWNER_ID
        or BOT_OWNER_ID == 0
    ):
        await message.answer(
            "Импорт доступен только владельцу бота в личных сообщениях."
        )
        return

    document = message.document

    if document.file_size and document.file_size > 5_000_000:
        await message.answer(
            "Файл слишком большой (максимум 5 МБ)."
        )
        return

    if not (document.file_name or "").lower().endswith(".csv"):
        await message.answer(
            "Пришли файл CSV с колонками club,name,pos,age,rating."
        )
        return

    buffer = await bot.download(document)

    try:
        csv_text = buffer.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        await message.answer(
            "Сохрани CSV в кодировке UTF-8."
        )
        return

    added, errors = db.import_csv_text(
        csv_text,
        replace=True,
    )

    if errors and added == 0:
        await message.answer(
            "Каталог не загружен:\n" + "\n".join(errors[:10])
        )
        return

    reply = (
        f"Обработано игроков: {added}. Каталог обновлён."
    )

    if errors:
        reply += (
            "\nОшибки (первые 10):\n"
            + "\n".join(errors[:10])
        )

        if len(errors) > 10:
            reply += (
                f"\n… и ещё {len(errors) - 10} ошибок."
            )

    reply += (
        "\nВ уже созданных лигах составы не меняются; "
        "новые данные применятся к новым лигам."
    )

    await message.answer(reply)


@dp.message(F.reply_to_message, F.text, ~F.text.startswith("/"))
async def reply_pick(message: Message):
    if message.chat.type not in GROUP_TYPES:
        return

    replied = message.reply_to_message

    if not replied or not replied.from_user:
        return

    if replied.from_user.id != BOT_ID:
        return

    if not (replied.text or "").startswith("Выбор клуба"):
        return

    await try_pick(message, message.text)


async def main():
    global BOT_ID

    db.init_db()

    if SEED_PATH.is_file():
        added, errors = db.load_seed_if_empty(
            str(SEED_PATH)
        )
        log.info(
            "Стартовый каталог: добавлено %s, ошибок %s",
            added,
            len(errors),
        )

        if errors:
            log.warning(
                "Ошибки стартового CSV: %s",
                errors[:10],
            )
    else:
        log.warning(
            "Файл %s не найден. Каталог можно загрузить через /import.",
            SEED_PATH.name,
        )

    me = await bot.get_me()
    BOT_ID = me.id

    commands = [
        BotCommand(command="start", description="Начать"),
        BotCommand(
            command="league",
            description="Создать лигу (админ группы)",
        ),
        BotCommand(command="clubs", description="Список клубов"),
        BotCommand(
            command="club",
            description="Занять клуб: /club Название",
        ),
        BotCommand(
            command="myclub",
            description="Мой клуб и состав",
        ),
        BotCommand(
            command="setrating",
            description="Изменить рейтинг (админ)",
        ),
        BotCommand(
            command="import",
            description="Загрузить CSV (владелец бота)",
        ),
        BotCommand(
            command="myid",
            description="Узнать свой ID",
        ),
    ]

    await bot.set_my_commands(commands)
    await bot.delete_webhook(drop_pending_updates=True)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
