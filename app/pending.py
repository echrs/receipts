import json
import sqlite3

from .db import extra_photos_json, insert_returning_id, photo_list

QUEUED, FAILED, READY = "queued", "failed", "ready"


class NotFound(LookupError):
    pass


def _row_to_entry(row) -> dict:
    entry = dict(row)
    entry["draft"] = json.loads(entry["draft"]) if entry["draft"] else None
    entry["photos"] = photo_list(entry["photo"], entry.pop("extra_photos", None))
    return entry


def create(conn: sqlite3.Connection, photos: list[str]) -> dict:
    entry_id = insert_returning_id(
        conn,
        "INSERT INTO pending (photo, extra_photos, status) VALUES (?, ?, ?)",
        (photos[0], extra_photos_json(photos), QUEUED),
    )
    conn.commit()
    return get(conn, entry_id)


def get(conn: sqlite3.Connection, entry_id: int) -> dict:
    row = conn.execute("SELECT * FROM pending WHERE id = ?", (entry_id,)).fetchone()
    if not row:
        raise NotFound(entry_id)
    return _row_to_entry(row)


def find_by_any_photo(conn: sqlite3.Connection, photo: str) -> dict | None:
    return next((entry for entry in list_all(conn) if photo in entry["photos"]), None)


def list_all(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM pending ORDER BY created_at DESC, id DESC").fetchall()
    return [_row_to_entry(r) for r in rows]


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]


def mark_ready(conn: sqlite3.Connection, entry_id: int, draft: dict) -> dict:
    _update(conn, entry_id, READY, draft=json.dumps(draft), error=None)
    return get(conn, entry_id)


def mark_failed(conn: sqlite3.Connection, entry_id: int, error: str) -> dict:
    _update(conn, entry_id, FAILED, draft=None, error=error)
    return get(conn, entry_id)


def _update(conn, entry_id: int, status: str, draft: str | None, error: str | None) -> None:
    changed = conn.execute(
        """UPDATE pending SET status = ?, draft = COALESCE(?, draft), last_error = ?,
                  attempts = attempts + 1, updated_at = datetime('now')
           WHERE id = ?""",
        (status, draft, error, entry_id),
    ).rowcount
    conn.commit()
    if not changed:
        raise NotFound(entry_id)


def delete(conn: sqlite3.Connection, entry_id: int) -> dict:
    entry = get(conn, entry_id)
    conn.execute("DELETE FROM pending WHERE id = ?", (entry_id,))
    conn.commit()
    return entry


def delete_without_commit(conn: sqlite3.Connection, first_photo: str) -> None:
    conn.execute("DELETE FROM pending WHERE photo = ?", (first_photo,))
