
import os
import sqlite3
from pathlib import Path

from aiohttp import web

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(
    os.getenv(
        "FOOTBALL_DB_PATH",
        str(BASE_DIR.parent / "game.db")
    )
)

routes = web.RouteTableDef()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@routes.get("/api/health")
async def health(request):
    return web.json_response({
        "status": "ok",
        "database_exists": DB_PATH.is_file()
    })


@routes.get("/api/clubs")
async def clubs(request):
    chat_id = request.query.get("chat_id")

    if not chat_id or not chat_id.lstrip("-").isdigit():
        return web.json_response(
            {"error": "Нужен chat_id"},
            status=400
        )

    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT id, league, name, owner_name, budget
            FROM clubs
            WHERE league_id = ?
            ORDER BY league, name
            """,
            (int(chat_id),)
        ).fetchall()

        return web.json_response({
            "clubs": [dict(row) for row in rows]
        })
    except sqlite3.Error:
        return web.json_response(
            {"error": "Ошибка базы данных"},
            status=500
        )
    finally:
        conn.close()


@routes.get("/api/squad/{club_id}")
async def squad(request):
    try:
        club_id = int(request.match_info["club_id"])
    except ValueError:
        return web.json_response(
            {"error": "Неверный club_id"},
            status=400
        )

    conn = get_db()
    try:
        club = conn.execute(
            "SELECT id, name, budget FROM clubs WHERE id = ?",
            (club_id,)
        ).fetchone()

        if not club:
            return web.json_response(
                {"error": "Клуб не найден"},
                status=404
            )

        players = conn.execute(
            """
            SELECT id, name, pos, age, rating, apps, goals, assists
            FROM players
            WHERE club_id = ?
            ORDER BY rating DESC
            """,
            (club_id,)
        ).fetchall()

        return web.json_response({
            "club": dict(club),
            "players": [dict(player) for player in players]
        })
    except sqlite3.Error:
        return web.json_response(
            {"error": "Ошибка базы данных"},
            status=500
        )
    finally:
        conn.close()


app = web.Application()
app.add_routes(routes)

if __name__ == "__main__":
    web.run_app(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080"))
    )
