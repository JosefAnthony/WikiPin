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
    image_sha1 TEXT,
    license TEXT,
    source TEXT,
    author TEXT,
    image_width INTEGER,
    image_height INTEGER,
    qid TEXT,
    commons_file TEXT,
    commons_status TEXT,
    wikidata_status TEXT,
    combined_status TEXT,
    qid_confirmed INTEGER NOT NULL DEFAULT 0,
    new_item_confirmed INTEGER NOT NULL DEFAULT 0,
    publish_error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id)
);
"""


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def ensure_image_unique_index(conn):
    """Enforce image deduplication at the database level when possible."""
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_submissions_image_sha1 "
            "ON submissions(image_sha1) WHERE image_sha1 IS NOT NULL"
        )
    except sqlite3.IntegrityError:
        # Existing duplicate rows prevent the index; the app also checks in code.
        pass


def init_db():
    with closing(get_connection()) as conn:
        conn.executescript(SCHEMA)
        existing = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
        migrations = {
            "image_sha1": "TEXT",
            "license": "TEXT",
            "source": "TEXT",
            "author": "TEXT",
            "qid_confirmed": "INTEGER NOT NULL DEFAULT 0",
            "new_item_confirmed": "INTEGER NOT NULL DEFAULT 0",
            "publish_error": "TEXT",
        }
        for column, definition in migrations.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE submissions ADD COLUMN {column} {definition}")
        ensure_image_unique_index(conn)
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
                latitude, longitude, photo, image_sha1, license, source, author,
                image_width, image_height, qid, commons_file, commons_status,
                wikidata_status, combined_status, qid_confirmed, new_item_confirmed,
                publish_error
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                s["id"], s.get("user_id"), s.get("username"), s.get("campaign"),
                s["site_name"], s.get("site_type"), s.get("description"),
                s["latitude"], s["longitude"], s.get("photo"), s.get("image_sha1"),
                s.get("license"), s.get("source"), s.get("author"),
                s.get("image_width"), s.get("image_height"), s.get("qid"),
                s.get("commons_file"), s.get("commons_status"),
                s.get("wikidata_status"), s.get("combined_status"),
                int(bool(s.get("qid_confirmed"))), int(bool(s.get("new_item_confirmed"))),
                s.get("publish_error"),
            ),
        )
        conn.commit()


def update_submission(sid, **fields):
    with closing(get_connection()) as conn:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE submissions SET {sets} WHERE id = ?", (*fields.values(), sid))
        conn.commit()


def delete_submission(sid):
    with closing(get_connection()) as conn:
        cur = conn.execute("DELETE FROM submissions WHERE id = ?", (sid,))
        conn.commit()
        if cur.rowcount:
            ensure_image_unique_index(conn)
            conn.commit()
        return cur.rowcount > 0


def find_submission_by_image_sha1(image_sha1):
    if not image_sha1:
        return None
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM submissions WHERE image_sha1 = ? ORDER BY created_at ASC LIMIT 1",
            (image_sha1,),
        ).fetchone()
        return dict(row) if row else None


def get_submission(sid):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM submissions WHERE id = ?", (sid,)).fetchone()
        return dict(row) if row else None


def list_submissions():
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT * FROM submissions ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


# A contribution counts as published once both sides exist.  Some older rows
# were uploaded before combined_status was finalised, so check the links too.
PUBLISHED_CONDITION = (
    "(combined_status = 'PUBLISHED' "
    "OR (COALESCE(commons_file, '') <> '' AND COALESCE(qid, '') <> ''))"
)


def list_open_submissions(username):
    """Unpublished drafts owned by one contributor, newest first."""
    if not username:
        return []
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT * FROM submissions "
            "WHERE username = ? AND NOT " + PUBLISHED_CONDITION + " "
            "ORDER BY created_at DESC",
            (username,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_published_submissions(username=None):
    """Published contributions, newest first.

    Pass a username to limit the list to one contributor; omit it for the
    public map, which should only show contributions that really exist on
    Commons and Wikidata.
    """
    sql = "SELECT * FROM submissions WHERE " + PUBLISHED_CONDITION
    params = ()
    if username:
        sql += " AND username = ?"
        params = (username,)
    sql += " ORDER BY created_at DESC"
    with closing(get_connection()) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def new_id():
    return uuid.uuid4().hex[:12]
