import logging
import os
import re
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .db import extra_photos_json, photo_list

PHOTO_NAME_PATTERN = re.compile(r"^[0-9a-f]{32}\.jpg$")
DEFAULT_RETENTION_DAYS = 90
NEVER = "never"

log = logging.getLogger("app.photos")


def parse_retention_days(value: str | None) -> int | None:
    text = (value or "").strip().lower()
    if not text:
        return DEFAULT_RETENTION_DAYS
    if text == NEVER:
        return None
    try:
        days = int(text)
    except ValueError:
        days = -1
    if days < 0:
        log.warning(
            "PHOTO_RETENTION_DAYS=%r isn't a number of days or 'never'; using %d", value, DEFAULT_RETENTION_DAYS
        )
        return DEFAULT_RETENTION_DAYS
    return days


def configured_retention_days() -> int | None:
    return parse_retention_days(os.environ.get("PHOTO_RETENTION_DAYS"))


def _sqlite_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _delete_file(photos_dir: Path, name: str) -> bool:
    if not PHOTO_NAME_PATTERN.match(name):
        log.warning("not deleting %r: not a photo file name", name)
        return False
    root = photos_dir.resolve()
    path = (root / name).resolve()
    if path.parent != root:
        log.warning("not deleting %r: outside %s", name, root)
        return False
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        log.warning("couldn't delete %s: %s", path, e)
        return False
    return True


def _keep_for_next_cleanup(conn: sqlite3.Connection, receipt_id: int, undeleted: list[str]) -> None:
    conn.execute(
        "UPDATE receipts SET photo = ?, extra_photos = ? WHERE id = ?",
        (undeleted[0], extra_photos_json(undeleted), receipt_id),
    )


def delete_expired_photos(
    conn: sqlite3.Connection, photos_dir: Path, days: int | None, now: datetime | None = None
) -> int:
    if days is None:
        return 0
    now = now or datetime.now(UTC)
    rows = conn.execute(
        """SELECT id, photo, extra_photos FROM receipts
           WHERE photo IS NOT NULL AND created_at <= ?
             AND photo NOT IN (SELECT photo FROM pending)""",
        (_sqlite_utc(now - timedelta(days=days)),),
    ).fetchall()
    deleted = 0
    for row in rows:
        names = photo_list(row["photo"], row["extra_photos"])
        undeleted = [name for name in names if not _delete_file(photos_dir, name)]
        deleted += len(names) - len(undeleted)
        if undeleted == names:
            continue
        if undeleted:
            _keep_for_next_cleanup(conn, row["id"], undeleted)
            continue
        conn.execute(
            """UPDATE receipts SET photo = NULL, extra_photos = NULL,
                      photo_deleted_at = ?, photo_deleted_after_days = ?
               WHERE id = ?""",
            (_sqlite_utc(now), days, row["id"]),
        )
    conn.commit()
    return deleted


def main() -> int:
    from dotenv import load_dotenv

    from . import db

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    data_dir = Path(os.environ.get("RECEIPTS_DATA_DIR") or Path(__file__).resolve().parent.parent)
    load_dotenv(data_dir / ".env")
    days = configured_retention_days()
    conn = db.connect(os.environ.get("RECEIPTS_DB") or data_dir / "receipts.db")
    try:
        db.init(conn)
        deleted = delete_expired_photos(conn, Path(os.environ.get("RECEIPTS_PHOTOS_DIR") or data_dir / "photos"), days)
    finally:
        conn.close()
    policy = "kept forever" if days is None else f"older than {days} days"
    print(f"photo cleanup ok: deleted {deleted} receipt photos ({policy})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
