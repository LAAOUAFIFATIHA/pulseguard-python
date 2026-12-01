"""SQLite storage. Only 10 s summaries of each run are saved, never raw ECG."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  name TEXT NOT NULL,
  age INTEGER, sex TEXT, level TEXT DEFAULT 'casual', resting_hr INTEGER,
  rating INTEGER DEFAULT 500, rating_peak INTEGER DEFAULT 500, runs_rated INTEGER DEFAULT 0,
  share_status INTEGER DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  started_at TEXT NOT NULL, scenario TEXT, seconds INTEGER, distance_m INTEGER,
  avg_hr INTEGER, max_hr INTEGER, avg_temp_c REAL, avg_humidity REAL, moving_percent INTEGER,
  urgent INTEGER DEFAULT 0, endurance INTEGER, zones TEXT, drift_bpm REAL,
  rating_delta INTEGER DEFAULT 0, reasons TEXT, summary TEXT, blocks TEXT,
  plan_id INTEGER, shared INTEGER DEFAULT 0, report TEXT
);
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL,
  owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS team_members (
  team_id INTEGER REFERENCES teams(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY (team_id, user_id)
);
CREATE TABLE IF NOT EXISTS live_status (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  state TEXT, urgent INTEGER DEFAULT 0, hr INTEGER, alerts TEXT, lat REAL, lon REAL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS friends (
  from_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  to_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  status TEXT DEFAULT 'pending',
  PRIMARY KEY (from_id, to_id)
);
CREATE TABLE IF NOT EXISTS challenges (
  id INTEGER PRIMARY KEY,
  from_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  to_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  km REAL NOT NULL, days INTEGER NOT NULL, status TEXT DEFAULT 'pending',
  created_at TEXT, accepted_at TEXT, deadline TEXT, winner_id INTEGER
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT, title TEXT, source TEXT, plan TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT, design TEXT, quantity INTEGER, unit INTEGER, subtotal INTEGER,
  shipping INTEGER, total INTEGER, delivery TEXT, status TEXT DEFAULT 'received'
);
CREATE TABLE IF NOT EXISTS ai_log (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  at TEXT, job TEXT, source TEXT, model TEXT, ms INTEGER
);
"""

JSON_FIELDS = {"zones", "reasons", "summary", "blocks", "alerts", "design", "delivery", "plan"}


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


def row(r: sqlite3.Row | None) -> dict | None:
    """sqlite Row -> dict, with JSON columns decoded."""
    if r is None:
        return None
    d = dict(r)
    for k in JSON_FIELDS & d.keys():
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return d


def rows(rs) -> list[dict]:
    return [row(r) for r in rs]


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


# ── users ────────────────────────────────────────────────────────────────────
def create_user(con, email, username, password_hash, name) -> int:
    cur = con.execute(
        "INSERT INTO users (email, username, password_hash, name, created_at) VALUES (?, ?, ?, ?, ?)",
        (email.lower(), username.lower(), password_hash, name, now()))
    con.commit()
    return cur.lastrowid


def user_by_id(con, uid):
    return row(con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def user_by_login(con, login):
    login = login.strip().lower()
    return row(con.execute("SELECT * FROM users WHERE email = ? OR username = ?", (login, login)).fetchone())


def update_profile(con, uid, **fields):
    allowed = {"name", "age", "sex", "level", "resting_hr", "share_status"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if fields:
        con.execute(f"UPDATE users SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), uid))
        con.commit()


def delete_user(con, uid):
    con.execute("DELETE FROM users WHERE id = ?", (uid,))
    con.commit()


# ── runs ─────────────────────────────────────────────────────────────────────
def save_run(con, uid, run: dict) -> int:
    cols = ["started_at", "scenario", "seconds", "distance_m", "avg_hr", "max_hr", "avg_temp_c", "avg_humidity",
            "moving_percent", "urgent", "endurance", "zones", "drift_bpm", "rating_delta", "reasons", "summary",
            "blocks", "plan_id"]
    values = [dumps(run.get(c)) if c in JSON_FIELDS else run.get(c) for c in cols]
    cur = con.execute(f"INSERT INTO runs (user_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                      (uid, *values))
    con.commit()
    return cur.lastrowid


def runs_of(con, uid, limit=200):
    return rows(con.execute("SELECT * FROM runs WHERE user_id = ? ORDER BY started_at DESC LIMIT ?", (uid, limit)))


def run_by_id(con, uid, run_id):
    return row(con.execute("SELECT * FROM runs WHERE id = ? AND user_id = ?", (run_id, uid)).fetchone())


# ── friends ──────────────────────────────────────────────────────────────────
def friend_ids(con, uid) -> list[int]:
    rs = con.execute(
        "SELECT to_id AS f FROM friends WHERE from_id = ? AND status = 'accepted' "
        "UNION SELECT from_id FROM friends WHERE to_id = ? AND status = 'accepted'", (uid, uid))
    return [r["f"] for r in rs]


def friends_of(con, uid):
    ids = friend_ids(con, uid)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return rows(con.execute(f"SELECT id, username, name, rating FROM users WHERE id IN ({marks}) ORDER BY name", ids))


def pending_requests(con, uid):
    return rows(con.execute(
        "SELECT u.id, u.username, u.name FROM friends f JOIN users u ON u.id = f.from_id "
        "WHERE f.to_id = ? AND f.status = 'pending'", (uid,)))


def log_ai(con, uid, job, answer):
    con.execute("INSERT INTO ai_log (user_id, at, job, source, model, ms) VALUES (?, ?, ?, ?, ?, ?)",
                (uid, now(), job, answer.source.value, answer.model, answer.ms))
    con.commit()
