
import os
import sqlite3
import json
import hmac
import hashlib
import time

from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(
    os.getenv("FOOTBALL_DB_PATH", str(BASE_DIR.parent / "game.db"))
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

ALLOWED_ORIGIN = "https://efendiyevkenan19-cpu.github.io"


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def authenticate(request):
    if not BOT_TOKEN:
        raise web.HTTPServiceUnavailable(
            text="BOT_TOKEN не настроен на сервере"
        )

    init_data = request.headers.get("X-Telegram-Init-Data", "")

    if not init_data:
        raise web.HTTPUnauthorized(text="Открой приложение через Telegram")

    try:
        data = dict(parse_qsl(init_data, strict_parsing=True))
        received_hash = data.pop("hash")

        auth_date = int(data["auth_date"])

        if time.time() - auth_date > 86400 or auth_date > time.time() + 60:
            raise ValueError("Данные устарели")

        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("Неверная подпись")

        user = json.loads(data["user"])
        return user

    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise web.HTTPUnauthorized(text="Не удалось проверить Telegram")


@web.middleware
async def cors_middleware(request, handler):
    origin = request.headers.get("Origin")

    if request.method == "OPTIONS":
        response = web.Response(status=204)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = exc

    if origin == ALLOWED_ORIGIN:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = (
            "Content-Type, X-Telegram-Init-Data"
        )
        response.headers["Vary"] = "Origin"

    return response


def get_chat_id(request):
    value = request.query.get("chat_id", "")

    if not value.lstrip("-").isdigit():
        raise web.HTTPBadRequest(text="Неверный ID лиги")

    return int(value)


async def health(request):
    return web.json_response({
        "status": "ok",
        "database_exists": DB_PATH.is_file()
    })


async def leagues(request):
    authenticate(request)

    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT chat_id, title, season FROM leagues ORDER BY title"
        ).fetchall()

        return web.json_response({
            "leagues": [dict(row) for row in rows]
        })
    finally:
        conn.close()


async def clubs(request):
    user = authenticate(request)
    chat_id = get_chat_id(request)
    query = request.query.get("q", "").strip().casefold()

    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT id, league, name, owner_id, owner_name, budget
            FROM clubs
            WHERE league_id = ?
            ORDER BY league, name
            """,
            (chat_id,)
        ).fetchall()

        result = []

        for row in rows:
            club = dict(row)

            if query and query not in club["name"].casefold():
                continue

            owner_id = club.pop("owner_id")

            club["taken"] = owner_id is not None
            club["mine"] = owner_id == user["id"]

            result.append(club)

        return web.json_response({"clubs": result})

    finally:
        conn.close()


async def claim(request):
    user = authenticate(request)

    try:
        data = await request.json()
        chat_id = int(data["chat_id"])
        club_id = int(data["club_id"])
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest(text="Неверные данные")

    user_id = int(user["id"])
    user_name = user.get("first_name", "Игрок")

    if user.get("last_name"):
        user_name += " " + user["last_name"]

    conn = get_db()

    try:
        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            "SELECT id, name FROM clubs WHERE league_id=? AND owner_id=?",
            (chat_id, user_id)
        ).fetchone()

        if existing:
            conn.rollback()
            return web.json_response({
                "status": "has_club",
                "message": "У тебя уже есть клуб",
                "club": existing["name"]
            }, status=409)

        cursor = conn.execute(
            """
            UPDATE clubs
            SET owner_id=?, owner_name=?
            WHERE id=? AND league_id=? AND owner_id IS NULL
            """,
            (user_id, user_name, club_id, chat_id)
        )

        if cursor.rowcount == 1:
            conn.commit()
            return web.json_response({
                "status": "ok",
                "message": "Клуб успешно выбран"
            })

        exists = conn.execute(
            "SELECT id FROM clubs WHERE id=? AND league_id=?",
            (club_id, chat_id)
        ).fetchone()

        conn.rollback()

        if exists:
            return web.json_response({
                "status": "taken",
                "message": "Этот клуб уже занят"
            }, status=409)

        return web.json_response({
            "status": "not_found",
            "message": "Клуб не найден"
        }, status=404)

    finally:
        conn.close()


async def squad(request):
    authenticate(request)

    try:
        club_id = int(request.match_info["club_id"])
    except ValueError:
        raise web.HTTPBadRequest(text="Неверный ID клуба")

    conn = get_db()

    try:
        club = conn.execute(
            "SELECT id, name, budget FROM clubs WHERE id=?",
            (club_id,)
        ).fetchone()

        if not club:
            raise web.HTTPNotFound(text="Клуб не найден")

        players = conn.execute(
            """
            SELECT id, name, pos, age, rating, apps, goals, assists
            FROM players
            WHERE club_id=?
            ORDER BY rating DESC
            """,
            (club_id,)
        ).fetchall()

        return web.json_response({
            "club": dict(club),
            "players": [dict(player) for player in players]
        })

    finally:
        conn.close()


app = web.Application(middlewares=[cors_middleware])

app.router.add_get("/api/health", health)
app.router.add_get("/api/leagues", leagues)
app.router.add_get("/api/clubs", clubs)
app.router.add_post("/api/claim", claim)
app.router.add_get("/api/squad/{club_id}", squad)


if __name__ == "__main__":
    web.run_app(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080"))
    )
