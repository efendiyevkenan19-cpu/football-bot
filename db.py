"""SQLite storage for the football career bot."""
from __future__ import annotations

import csv
import io
import os
import sqlite3
from typing import Iterable

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game.db")
POSITIONS = ("GK", "DEF", "MID", "FWD")
START_BUDGET = 100_000_000


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS catalog (
                league TEXT NOT NULL DEFAULT '',
                club TEXT NOT NULL,
                name TEXT NOT NULL,
                pos TEXT NOT NULL CHECK(pos IN ('GK','DEF','MID','FWD')),
                age INTEGER NOT NULL CHECK(age BETWEEN 14 AND 50),
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 99),
                PRIMARY KEY (club, name)
            );
            CREATE TABLE IF NOT EXISTS leagues (
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                created_by INTEGER,
                season INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS clubs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                league_id INTEGER NOT NULL,
                league TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                owner_id INTEGER,
                owner_name TEXT,
                budget INTEGER NOT NULL,
                UNIQUE (league_id, name),
                FOREIGN KEY (league_id) REFERENCES leagues(chat_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                league_id INTEGER NOT NULL,
                club_id INTEGER,
                name TEXT NOT NULL,
                pos TEXT NOT NULL CHECK(pos IN ('GK','DEF','MID','FWD')),
                age INTEGER NOT NULL CHECK(age BETWEEN 14 AND 50),
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 99),
                apps INTEGER NOT NULL DEFAULT 0,
                goals INTEGER NOT NULL DEFAULT 0,
                assists INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (league_id) REFERENCES leagues(chat_id) ON DELETE CASCADE,
                FOREIGN KEY (club_id) REFERENCES clubs(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_players_club ON players(club_id);
            CREATE INDEX IF NOT EXISTS idx_players_league ON players(league_id);
            CREATE INDEX IF NOT EXISTS idx_clubs_owner ON clubs(league_id, owner_id);
            """
        )
        # Safe migration for databases created by earlier bot versions.
        catalog_columns = {row[1] for row in conn.execute("PRAGMA table_info(catalog)")}
        if "league" not in catalog_columns:
            conn.execute("ALTER TABLE catalog ADD COLUMN league TEXT NOT NULL DEFAULT ''")
        club_columns = {row[1] for row in conn.execute("PRAGMA table_info(clubs)")}
        if "league" not in club_columns:
            conn.execute("ALTER TABLE clubs ADD COLUMN league TEXT NOT NULL DEFAULT ''")
        conn.commit()
    finally:
        conn.close()


def import_csv_text(text: str, replace: bool = False) -> tuple[int, list[str]]:
    """Import catalog rows. Returns (accepted row count, validation errors)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    needed = {"club", "name", "pos", "age", "rating"}
    fields = {(field or "").strip().lower() for field in (reader.fieldnames or [])}
    if not needed.issubset(fields):
        return 0, ["Нужны колонки: club,name,pos,age,rating (league необязательна)"]

    rows: list[tuple[str, str, str, str, int, int]] = []
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    for line_no, raw in enumerate(reader, start=2):
        row = {
            (key or "").strip().lower(): (value or "").strip()
            for key, value in raw.items()
            if key is not None
        }
        try:
            league = row.get("league", "")
            club = row.get("club", "")
            name = row.get("name", "")
            pos = row.get("pos", "").upper()
            age = int(row.get("age", ""))
            rating = int(row.get("rating", ""))
            if not club or not name:
                raise ValueError("пустой клуб или имя")
            if pos not in POSITIONS:
                raise ValueError("позиция должна быть GK, DEF, MID или FWD")
            if not 14 <= age <= 50:
                raise ValueError("возраст должен быть 14–50")
            if not 1 <= rating <= 99:
                raise ValueError("рейтинг должен быть 1–99")
            key = (club.casefold(), name.casefold())
            if key in seen:
                raise ValueError("повтор игрока в файле")
            seen.add(key)
            rows.append((league, club, name, pos, age, rating))
        except (ValueError, KeyError) as exc:
            errors.append(f"строка {line_no}: {exc}")

    if rows:
        conn = connect()
        try:
            if replace:
                active_leagues = conn.execute("SELECT COUNT(*) FROM leagues").fetchone()[0]
                if active_leagues:
                    return 0, ["Каталог нельзя заменить, пока уже существуют лиги. Сначала сохрани нужные данные или создай новый файл базы."]
                conn.execute("DELETE FROM catalog")
            conn.executemany(
                "INSERT INTO catalog (league, club, name, pos, age, rating) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(club, name) DO UPDATE SET "
                "league=excluded.league, pos=excluded.pos, age=excluded.age, rating=excluded.rating",
                rows,
            )
            conn.commit()
        finally:
            conn.close()
    return len(rows), errors


def load_seed_if_empty(path: str) -> tuple[int, list[str]]:
    conn = connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM catalog").fetchone()[0]
    finally:
        conn.close()
    if count == 0 and os.path.isfile(path):
        with open(path, encoding="utf-8-sig", newline="") as file:
            return import_csv_text(file.read())
    return 0, []


def create_league(chat_id: int, title: str, user_id: int) -> str:
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM leagues WHERE chat_id=?", (chat_id,)).fetchone():
            conn.rollback()
            return "exists"
        catalog = conn.execute(
            "SELECT league, club, name, pos, age, rating FROM catalog "
            "ORDER BY CASE league "
            "WHEN 'Англия — Премьер-лига' THEN 1 WHEN 'Испания — Ла Лига' THEN 2 "
            "WHEN 'Италия — Серия А' THEN 3 WHEN 'Германия — Бундеслига' THEN 4 "
            "WHEN 'Франция — Лига 1' THEN 5 ELSE 99 END, club, name"
        ).fetchall()
        if not catalog:
            conn.rollback()
            return "empty"
        conn.execute(
            "INSERT INTO leagues(chat_id,title,created_by) VALUES(?,?,?)",
            (chat_id, title, user_id),
        )
        club_ids: dict[str, int] = {}
        for player in catalog:
            club_name = player["club"]
            if club_name not in club_ids:
                cursor = conn.execute(
                    "INSERT INTO clubs(league_id,league,name,budget) VALUES(?,?,?,?)",
                    (chat_id, player["league"], club_name, START_BUDGET),
                )
                club_ids[club_name] = int(cursor.lastrowid)
            conn.execute(
                "INSERT INTO players(league_id,club_id,name,pos,age,rating) VALUES(?,?,?,?,?,?)",
                (chat_id, club_ids[club_name], player["name"], player["pos"], player["age"], player["rating"]),
            )
        conn.commit()
        return "ok"
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_league(chat_id: int):
    conn = connect()
    try:
        return conn.execute("SELECT * FROM leagues WHERE chat_id=?", (chat_id,)).fetchone()
    finally:
        conn.close()


def list_clubs(chat_id: int):
    conn = connect()
    try:
        return conn.execute(
            "SELECT * FROM clubs WHERE league_id=? ORDER BY "
            "CASE league WHEN 'Англия — Премьер-лига' THEN 1 "
            "WHEN 'Испания — Ла Лига' THEN 2 WHEN 'Италия — Серия А' THEN 3 "
            "WHEN 'Германия — Бундеслига' THEN 4 WHEN 'Франция — Лига 1' THEN 5 ELSE 99 END, name",
            (chat_id,),
        ).fetchall()
    finally:
        conn.close()


def get_club(club_id: int):
    conn = connect()
    try:
        return conn.execute("SELECT * FROM clubs WHERE id=?", (club_id,)).fetchone()
    finally:
        conn.close()


def user_club(chat_id: int, user_id: int):
    conn = connect()
    try:
        return conn.execute(
            "SELECT * FROM clubs WHERE league_id=? AND owner_id=?", (chat_id, user_id)
        ).fetchone()
    finally:
        conn.close()


def claim_club(chat_id: int, club_id: int, user_id: int, user_name: str) -> str:
    """Atomically assign one club, preventing two users claiming it simultaneously."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM clubs WHERE league_id=? AND owner_id=?", (chat_id, user_id)
        ).fetchone():
            conn.rollback()
            return "has_club"
        cursor = conn.execute(
            "UPDATE clubs SET owner_id=?, owner_name=? "
            "WHERE id=? AND league_id=? AND owner_id IS NULL",
            (user_id, user_name, club_id, chat_id),
        )
        if cursor.rowcount == 1:
            conn.commit()
            return "ok"
        exists = conn.execute(
            "SELECT 1 FROM clubs WHERE id=? AND league_id=?", (club_id, chat_id)
        ).fetchone()
        conn.rollback()
        return "taken" if exists else "not_found"
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def squad(club_id: int):
    conn = connect()
    try:
        return conn.execute(
            "SELECT * FROM players WHERE club_id=? ORDER BY "
            "CASE pos WHEN 'GK' THEN 1 WHEN 'DEF' THEN 2 WHEN 'MID' THEN 3 ELSE 4 END, "
            "rating DESC, name",
            (club_id,),
        ).fetchall()
    finally:
        conn.close()


def set_rating(chat_id: int, player_id: int, rating: int):
    if not 1 <= rating <= 99:
        return None
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE players SET rating=? WHERE id=? AND league_id=?",
            (rating, player_id, chat_id),
        )
        player = conn.execute(
            "SELECT * FROM players WHERE id=? AND league_id=?", (player_id, chat_id)
        ).fetchone() if cursor.rowcount else None
        conn.commit()
        return player
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def norm(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


ALIASES = {
    "псж": "пари сен-жермен", "пси": "пари сен-жермен", "псж франция": "пари сен-жермен",
    "ман сити": "манчестер сити", "манчестер с": "манчестер сити", "сити": "манчестер сити",
    "ман юнайтед": "манчестер юнайтед", "ман юн": "манчестер юнайтед", "юнайтед": "манчестер юнайтед",
    "барса": "барселона", "реал": "реал мадрид", "атлетико": "атлетико мадрид",
    "байер": "байер 04", "леверкузен": "байер 04", "лейпциг": "рб лейпциг",
    "дортмунд": "боруссия дортмунд", "гладбах": "боруссия мёнхенгладбах",
    "мёнхенгладбах": "боруссия мёнхенгладбах", "франкфурт": "айнтрахт франкфурт",
    "марсель": "олимпик марсель", "лион": "олимпик лион", "тоттенхем": "тоттенхэм",
    "спёрс": "тоттенхэм", "ньюкасл юнайтед": "ньюкасл", "вест хэм": "вест хэм",
    "ювентус турин": "ювентус", "юве": "ювентус", "интер милан": "интер",
    "бильбао": "атлетик бильбао", "сосьедад": "реал сосьедад", "бетис": "реал бетис",
    "манчестер": "манчестер юнайтед", "париж": "париж фк",
}


def find_clubs(chat_id: int, query: str):
    q = norm(query)
    q = norm(ALIASES.get(q, q))
    if not q:
        return []
    clubs = list_clubs(chat_id)
    exact = [club for club in clubs if norm(club["name"]) == q]
    if exact:
        return exact
    starts = [club for club in clubs if norm(club["name"]).startswith(q)]
    if starts:
        return starts
    return [club for club in clubs if q in norm(club["name"])]
