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

CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    objectives TEXT,
    organizer TEXT,
    start_date TEXT,
    end_date TEXT,
    location TEXT,
    commons_category TEXT,
    project_url TEXT,
    target_photos INTEGER,
    target_items INTEGER,
    target_contributors INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    client_id TEXT,
    user_id INTEGER,
    username TEXT,
    campaign TEXT,
    campaign_id TEXT,
    site_name TEXT NOT NULL,
    site_type TEXT,
    site_type_qid TEXT,
    description TEXT,
    commons_category TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    photo TEXT,
    image_sha1 TEXT,
    license TEXT,
    license_wikitext TEXT,
    work_origin TEXT,
    authorship TEXT,
    source_author TEXT,
    source_url TEXT,
    source TEXT,
    author TEXT,
    image_width INTEGER,
    image_height INTEGER,
    qid TEXT,
    statements TEXT,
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

CREATE TABLE IF NOT EXISTS submission_photos (
    id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    photo TEXT NOT NULL,
    image_sha1 TEXT,
    image_width INTEGER,
    image_height INTEGER,
    commons_file TEXT,
    commons_status TEXT,
    publish_error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (submission_id) REFERENCES submissions(id) ON DELETE CASCADE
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


def ensure_client_unique_index(conn):
    """Keep one server record per offline queue/client identifier."""
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_submissions_client_id "
            "ON submissions(client_id) WHERE client_id IS NOT NULL AND client_id <> ''"
        )
    except sqlite3.IntegrityError:
        pass


def ensure_photo_unique_index(conn):
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_submission_photos_sha1 "
            "ON submission_photos(image_sha1) WHERE image_sha1 IS NOT NULL"
        )
    except sqlite3.IntegrityError:
        # Existing duplicate rows prevent the index; the app also checks in code.
        pass


def _migrate_submission_photos(conn):
    """Backfill the photo table for submissions created before multi-photo support."""
    rows = conn.execute(
        "SELECT * FROM submissions WHERE photo IS NOT NULL AND photo <> ''"
    ).fetchall()
    have_photos = {
        row[0] for row in conn.execute("SELECT DISTINCT submission_id FROM submission_photos")
    }
    for row in rows:
        if row["id"] in have_photos:
            continue
        try:
            conn.execute(
                "INSERT INTO submission_photos ("
                "id, submission_id, position, photo, image_sha1, image_width, image_height, "
                "commons_file, commons_status, publish_error"
                ") VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id(), row["id"], 0, row["photo"], row["image_sha1"],
                    row["image_width"], row["image_height"], row["commons_file"],
                    row["commons_status"] or "PENDING", row["publish_error"],
                ),
            )
        except sqlite3.IntegrityError:
            # A pre-existing duplicate SHA-1 cannot be stored in both rows; keep
            # the legacy submission row usable and let the code-level check work.
            conn.execute(
                "INSERT INTO submission_photos ("
                "id, submission_id, position, photo, image_sha1, image_width, image_height, "
                "commons_file, commons_status, publish_error"
                ") VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id(), row["id"], 0, row["photo"], None,
                    row["image_width"], row["image_height"], row["commons_file"],
                    row["commons_status"] or "PENDING", row["publish_error"],
                ),
            )


def init_db():
    with closing(get_connection()) as conn:
        conn.executescript(SCHEMA)
        existing = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
        migrations = {
            "client_id": "TEXT",
            "image_sha1": "TEXT",
            "campaign_id": "TEXT",
            "site_type_qid": "TEXT",
            "license": "TEXT",
            "license_wikitext": "TEXT",
            "work_origin": "TEXT",
            "authorship": "TEXT",
            "source_author": "TEXT",
            "source_url": "TEXT",
            "commons_category": "TEXT",
            "source": "TEXT",
            "author": "TEXT",
            "qid_confirmed": "INTEGER NOT NULL DEFAULT 0",
            "new_item_confirmed": "INTEGER NOT NULL DEFAULT 0",
            "statements": "TEXT",
            "publish_error": "TEXT",
        }
        for column, definition in migrations.items():
            if column not in existing:
                try:
                    conn.execute(f"ALTER TABLE submissions ADD COLUMN {column} {definition}")
                except sqlite3.OperationalError as exc:
                    # Another worker may have added the column concurrently.
                    if "duplicate column name" not in str(exc).lower():
                        raise
        existing_campaigns = {
            row[1] for row in conn.execute("PRAGMA table_info(campaigns)")
        }
        campaign_migrations = {
            "objectives": "TEXT",
            "organizer": "TEXT",
            "start_date": "TEXT",
            "end_date": "TEXT",
            "location": "TEXT",
            "target_photos": "INTEGER",
            "target_items": "INTEGER",
            "target_contributors": "INTEGER",
        }
        for column, definition in campaign_migrations.items():
            if column not in existing_campaigns:
                try:
                    conn.execute(
                        f"ALTER TABLE campaigns ADD COLUMN {column} {definition}"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).lower():
                        raise
        ensure_image_unique_index(conn)
        ensure_client_unique_index(conn)
        _migrate_submission_photos(conn)
        ensure_photo_unique_index(conn)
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


def list_campaigns(active_only=False):
    """Return campaigns newest first, including how many submissions use each."""
    sql = (
        "SELECT c.*, ("
        "SELECT COUNT(*) FROM submissions s WHERE s.campaign_id = c.id"
        ") AS submission_count FROM campaigns c"
    )
    if active_only:
        sql += " WHERE c.is_active = 1"
    sql += " ORDER BY c.created_at DESC, c.name COLLATE NOCASE ASC"
    with closing(get_connection()) as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(row) for row in rows]


def get_campaign(campaign_id):
    if not campaign_id:
        return None
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
    return dict(row) if row else None


def find_campaign_by_name(name, exclude_id=None):
    """Case-insensitive lookup used to prevent duplicate campaign names."""
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM campaigns WHERE lower(name) = lower(?) "
            "AND (? IS NULL OR id <> ?) LIMIT 1",
            (name, exclude_id, exclude_id),
        ).fetchone()
    return dict(row) if row else None


def create_campaign(campaign):
    campaign_id = campaign.get("id") or new_id()
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, description, objectives, organizer, "
            "start_date, end_date, location, commons_category, project_url, "
            "target_photos, target_items, target_contributors, is_active, created_by) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                campaign_id,
                campaign["name"],
                campaign.get("description") or None,
                campaign.get("objectives") or None,
                campaign.get("organizer") or None,
                campaign.get("start_date") or None,
                campaign.get("end_date") or None,
                campaign.get("location") or None,
                campaign.get("commons_category") or None,
                campaign.get("project_url") or None,
                campaign.get("target_photos"),
                campaign.get("target_items"),
                campaign.get("target_contributors"),
                int(bool(campaign.get("is_active", True))),
                campaign.get("created_by"),
            ),
        )
        conn.commit()
    return campaign_id


def update_campaign(campaign_id, **fields):
    if not fields:
        return False
    with closing(get_connection()) as conn:
        sets = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values())
        cur = conn.execute(
            f"UPDATE campaigns SET {sets}, updated_at = datetime('now') WHERE id = ?",
            (*values, campaign_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_campaign(campaign_id):
    with closing(get_connection()) as conn:
        used = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE campaign_id = ?", (campaign_id,)
        ).fetchone()[0]
        if used:
            return False
        cur = conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
        conn.commit()
        return cur.rowcount > 0


def toggle_campaign_active(campaign_id):
    """Toggle a campaign's active flag and return the new boolean, or None."""
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT is_active FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if not row:
            return None
        new_active = 0 if row["is_active"] else 1
        conn.execute(
            "UPDATE campaigns SET is_active = ?, updated_at = datetime('now') "
            "WHERE id = ?",
            (new_active, campaign_id),
        )
        conn.commit()
        return bool(new_active)


def create_submission(s, photos=None):
    photos = list(photos or [])
    if not photos and s.get("photo"):
        photos.append({
            "photo": s.get("photo"),
            "image_sha1": s.get("image_sha1"),
            "image_width": s.get("image_width"),
            "image_height": s.get("image_height"),
            "commons_file": s.get("commons_file"),
            "commons_status": s.get("commons_status"),
        })
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO submissions (
                id, client_id, user_id, username, campaign, campaign_id, site_name, site_type,
                site_type_qid, description, commons_category, latitude, longitude, photo, image_sha1,
                license, license_wikitext, work_origin, authorship, source_author,
                source_url, source, author, image_width, image_height, qid, statements,
                commons_file, commons_status, wikidata_status, combined_status,
                qid_confirmed, new_item_confirmed, publish_error
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                s["id"], s.get("client_id"), s.get("user_id"), s.get("username"),
                s.get("campaign"),
                s.get("campaign_id"), s["site_name"], s.get("site_type"),
                s.get("site_type_qid"), s.get("description"),
                s.get("commons_category"),
                s["latitude"], s["longitude"], s.get("photo"), s.get("image_sha1"),
                s.get("license"), s.get("license_wikitext"), s.get("work_origin"),
                s.get("authorship"), s.get("source_author"), s.get("source_url"),
                s.get("source"), s.get("author"),
                s.get("image_width"), s.get("image_height"), s.get("qid"),
                s.get("statements"), s.get("commons_file"), s.get("commons_status"),
                s.get("wikidata_status"), s.get("combined_status"),
                int(bool(s.get("qid_confirmed"))), int(bool(s.get("new_item_confirmed"))),
                s.get("publish_error"),
            ),
        )
        for position, photo in enumerate(photos):
            conn.execute(
                """
                INSERT INTO submission_photos (
                    id, submission_id, position, photo, image_sha1, image_width,
                    image_height, commons_file, commons_status, publish_error
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    photo.get("id") or new_id(), s["id"], position,
                    photo["photo"], photo.get("image_sha1"),
                    photo.get("image_width"), photo.get("image_height"),
                    photo.get("commons_file"),
                    photo.get("commons_status") or "PENDING",
                    photo.get("publish_error"),
                ),
            )
        conn.commit()


def update_submission(sid, **fields):
    with closing(get_connection()) as conn:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE submissions SET {sets} WHERE id = ?", (*fields.values(), sid))
        conn.commit()


def update_photo(photo_id, **fields):
    with closing(get_connection()) as conn:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE submission_photos SET {sets} WHERE id = ?",
            (*fields.values(), photo_id),
        )
        conn.commit()


def delete_submission(sid):
    with closing(get_connection()) as conn:
        cur = conn.execute("DELETE FROM submissions WHERE id = ?", (sid,))
        conn.commit()
        if cur.rowcount:
            ensure_image_unique_index(conn)
            ensure_photo_unique_index(conn)
            conn.commit()
        return cur.rowcount > 0


def find_submission_by_image_sha1(image_sha1):
    if not image_sha1:
        return None
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT s.*, p.id AS photo_id, p.photo AS matched_photo, "
            "p.commons_file AS matched_commons_file, "
            "p.commons_status AS matched_commons_status "
            "FROM submission_photos p JOIN submissions s ON s.id = p.submission_id "
            "WHERE p.image_sha1 = ? ORDER BY p.created_at ASC LIMIT 1",
            (image_sha1,),
        ).fetchone()
        if row:
            return dict(row)
        # Fallback for legacy rows created before the photos table existed.
        row = conn.execute(
            "SELECT * FROM submissions WHERE image_sha1 = ? ORDER BY created_at ASC LIMIT 1",
            (image_sha1,),
        ).fetchone()
        return dict(row) if row else None


def _photos_for(conn, submission_id):
    rows = conn.execute(
        "SELECT * FROM submission_photos WHERE submission_id = ? "
        "ORDER BY position ASC, created_at ASC",
        (submission_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_submission_photos(submission_id):
    with closing(get_connection()) as conn:
        return _photos_for(conn, submission_id)


def get_submission(sid):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM submissions WHERE id = ?", (sid,)).fetchone()
        if not row:
            return None
        submission = dict(row)
        submission["photos"] = _photos_for(conn, sid)
        return submission


def find_submission_by_client_id(client_id):
    """Find the submission an offline client already created for this queue id."""
    if not client_id:
        return None
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM submissions WHERE client_id = ? LIMIT 1",
            (client_id,),
        ).fetchone()
        if not row:
            return None
        submission = dict(row)
        submission["photos"] = _photos_for(conn, submission["id"])
        return submission


def list_submissions():
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT * FROM submissions ORDER BY created_at DESC").fetchall()
        submissions = []
        for row in rows:
            submission = dict(row)
            submission["photos"] = _photos_for(conn, row["id"])
            submissions.append(submission)
        return submissions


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
        submissions = []
        for row in rows:
            submission = dict(row)
            submission["photos"] = _photos_for(conn, row["id"])
            submissions.append(submission)
        return submissions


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
        submissions = []
        for row in rows:
            submission = dict(row)
            submission["photos"] = _photos_for(conn, row["id"])
            submissions.append(submission)
        return submissions


def _is_published_submission(submission):
    """Strict publish check used by campaign reporting.

    A contribution that uploaded to Commons but failed on Wikidata keeps its
    pre-selected QID, so the lenient map condition would misclassify it.  The
    campaign report therefore trusts the explicit combined status, with a
    fallback only for legacy rows that predate it.
    """
    status = submission.get("combined_status")
    if status == "PUBLISHED":
        return True
    if not status:
        return bool(submission.get("commons_file") and submission.get("qid"))
    return False


def campaign_report(campaign_id):
    """Return verified metrics, recent activity and history for a campaign.

    Counts come from the records written when publishing succeeds: a photo is
    counted once a Commons file exists, and Wikidata outcomes use the explicit
    created/updated status saved after the API call.  Nothing is estimated.
    """
    if not campaign_id:
        return None
    with closing(get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if not row:
            return None
        campaign = dict(row)

        aggregate = conn.execute(
            "SELECT "
            "COUNT(*) AS contributions, "
            "COUNT(DISTINCT CASE WHEN TRIM(COALESCE(username, '')) <> '' "
            "THEN username END) AS contributors, "
            "SUM(CASE WHEN combined_status = 'PUBLISHED' "
            "OR ((combined_status IS NULL OR combined_status = '') "
            "AND COALESCE(commons_file, '') <> '' AND COALESCE(qid, '') <> '') "
            "THEN 1 ELSE 0 END) AS published, "
            "SUM(CASE WHEN combined_status = 'PARTIAL_COMMONS' "
            "THEN 1 ELSE 0 END) AS partial, "
            "SUM(CASE WHEN combined_status = 'FAILED' THEN 1 ELSE 0 END) AS failed, "
            "COUNT(DISTINCT CASE WHEN wikidata_status = 'CREATED' "
            "AND COALESCE(qid, '') <> '' THEN qid END) AS items_created, "
            "COUNT(DISTINCT CASE WHEN wikidata_status = 'UPDATED' "
            "AND COALESCE(qid, '') <> '' THEN qid END) AS items_enriched, "
            "COUNT(DISTINCT CASE WHEN wikidata_status IN ('CREATED', 'UPDATED') "
            "AND COALESCE(qid, '') <> '' THEN qid END) AS items_total "
            "FROM submissions WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchone()

        photo_row = conn.execute(
            "SELECT COUNT(*) AS total_photos, "
            "SUM(CASE WHEN COALESCE(p.commons_file, '') <> '' THEN 1 ELSE 0 END) "
            "AS uploaded_photos "
            "FROM submission_photos p JOIN submissions s ON s.id = p.submission_id "
            "WHERE s.campaign_id = ?",
            (campaign_id,),
        ).fetchone()

        history_rows = conn.execute(
            "SELECT s.*, "
            "(SELECT COUNT(*) FROM submission_photos p "
            "WHERE p.submission_id = s.id) AS photo_count, "
            "(SELECT COUNT(*) FROM submission_photos p "
            "WHERE p.submission_id = s.id "
            "AND COALESCE(p.commons_file, '') <> '') AS uploaded_photo_count "
            "FROM submissions s WHERE s.campaign_id = ? "
            "ORDER BY s.created_at DESC, s.id DESC",
            (campaign_id,),
        ).fetchall()

    history = [dict(item) for item in history_rows]
    contributions = aggregate["contributions"] or 0
    published = aggregate["published"] or 0
    partial = aggregate["partial"] or 0
    failed = aggregate["failed"] or 0
    pending = max(0, contributions - published - partial - failed)
    total_photos = photo_row["total_photos"] or 0
    uploaded_photos = photo_row["uploaded_photos"] or 0

    recent_successes = [
        item for item in history if _is_published_submission(item)
    ][:10]
    recent_failures = [
        item for item in history
        if item.get("combined_status") in ("FAILED", "PARTIAL_COMMONS")
    ][:10]

    board = {}
    for item in history:
        uname = (item.get("username") or "").strip()
        if not uname:
            continue
        row = board.setdefault(uname, {
            "username": uname,
            "contributions": 0,
            "published": 0,
            "photos_uploaded": 0,
            "items_created": 0,
            "items_enriched": 0,
        })
        row["contributions"] += 1
        if _is_published_submission(item):
            row["published"] += 1
        row["photos_uploaded"] += item.get("uploaded_photo_count") or 0
        if item.get("wikidata_status") == "CREATED" and item.get("qid"):
            row["items_created"] += 1
        elif item.get("wikidata_status") == "UPDATED" and item.get("qid"):
            row["items_enriched"] += 1
    contributor_leaderboard = sorted(
        board.values(),
        key=lambda r: (-r["published"], -r["photos_uploaded"], -r["contributions"], r["username"].lower()),
    )

    return {
        "campaign": campaign,
        "contributor_leaderboard": contributor_leaderboard,
        "totals": {
            "contributions": contributions,
            "contributors": aggregate["contributors"] or 0,
            "published": published,
            "partial": partial,
            "failed": failed,
            "pending": pending,
            "total_photos": total_photos,
            "uploaded_photos": uploaded_photos,
            "items_created": aggregate["items_created"] or 0,
            "items_enriched": aggregate["items_enriched"] or 0,
            "items_total": aggregate["items_total"] or 0,
            "contribution_completion": (
                round(published * 100 / contributions) if contributions else 0
            ),
            "photo_completion": (
                round(uploaded_photos * 100 / total_photos) if total_photos else 0
            ),
        },
        "history": history,
        "recent_successes": recent_successes,
        "recent_failures": recent_failures,
    }


def new_id():
    return uuid.uuid4().hex[:12]
