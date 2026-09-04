import os
import sqlite3
import uuid
from contextlib import closing

from config import DB_PATH, DATA_DIR

os.makedirs(DATA_DIR, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    username TEXT,
    campaign TEXT,
    site_name TEXT NOT NULL,
    site_type TEXT,
    description TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    photo TEXT,
    image_width INTEGER,
    image_height INTEGER,
    qid TEXT,
    commons_file TEXT,
    commons_status TEXT,
    wikidata_status TEXT,
    combined_status TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id)
);
"""


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with closing(get_connection()) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def upsert_user(username):
    with closing(get_connection()) as conn:
        cur = conn.execute("SELECT id FROM users WHERE username = ?", (username,))
        row = cur.fetchone()
        if row:
            return row["id"]
        cur = conn.execute("INSERT INTO users (username) VALUES (?)", (username,))
        conn.commit()
        return cur.lastrowid


def create_submission(s):
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO submissions (
                id, user_id, username, campaign, site_name, site_type, description,
                latitude, longitude, photo, image_width, image_height, qid,
                commons_file, commons_status, wikidata_status, combined_status
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                s["id"], s.get("user_id"), s.get("username"), s.get("campaign"),
                s["site_name"], s.get("site_type"), s.get("description"),
                s["latitude"], s["longitude"], s.get("photo"),
                s.get("image_width"), s.get("image_height"), s.get("qid"),
                s.get("commons_file"), s.get("commons_status"),
                s.get("wikidata_status"), s.get("combined_status"),
            ),
        )
        conn.commit()


def update_submission(sid, **fields):
    with closing(get_connection()) as conn:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE submissions SET {sets} WHERE id = ?", (*fields.values(), sid))
        conn.commit()


def get_submission(sid):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM submissions WHERE id = ?", (sid,)).fetchone()
        return dict(row) if row else None


def list_submissions():
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT * FROM submissions ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def new_id():
    return uuid.uuid4().hex[:12]
