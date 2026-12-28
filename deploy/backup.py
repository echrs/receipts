import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path

PREFIX = "receipts-"
SUFFIX = ".tar.gz"
OWNER_ONLY_UMASK = 0o077
SECONDS_PER_DAY = 24 * 60 * 60


def copy_database(source: Path, target: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"integrity check failed on the copy: {result}")
    finally:
        dst.close()
        src.close()


def create_backup(data_dir: Path, backup_dir: Path, now: datetime | None = None) -> Path:
    database = data_dir / "receipts.db"
    if not database.exists():
        raise FileNotFoundError(f"no database at {database}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    final = backup_dir / f"{PREFIX}{(now or datetime.now()).strftime('%Y-%m-%d_%H%M%S')}{SUFFIX}"
    partial = final.with_name(final.name + ".partial")
    old_umask = os.umask(OWNER_ONLY_UMASK)
    try:
        with tempfile.TemporaryDirectory(dir=backup_dir, prefix=".tmp-") as tmp:
            db_copy = Path(tmp) / "receipts.db"
            copy_database(database, db_copy)
            with tarfile.open(partial, "w:gz") as tar:
                tar.add(db_copy, "receipts/receipts.db")
                if (data_dir / "photos").is_dir():
                    tar.add(data_dir / "photos", "receipts/photos")
                if (data_dir / ".env").is_file():
                    tar.add(data_dir / ".env", "receipts/.env")
        os.replace(partial, final)
    finally:
        os.umask(old_umask)
        partial.unlink(missing_ok=True)
    return final


def prune(backup_dir: Path, keep_days: int, new_archive: Path, now: float | None = None) -> list[Path]:
    cutoff = (now or time.time()) - keep_days * SECONDS_PER_DAY
    removed = []
    for path in backup_dir.glob(f"{PREFIX}*"):
        if path == new_archive or not (path.name.endswith(SUFFIX) or path.name.endswith(".partial")):
            continue
        if path.stat().st_mtime < cutoff:
            path.unlink()
            removed.append(path)
    return removed


def main() -> int:
    data_dir = Path(os.environ.get("RECEIPTS_DATA_DIR", "/var/lib/receipts"))
    backup_dir = Path(os.environ.get("BACKUP_DIR", "/var/backups/receipts"))
    keep_days = int(os.environ.get("BACKUP_KEEP_DAYS", "14"))
    try:
        archive = create_backup(data_dir, backup_dir)
    except Exception as e:
        print(f"backup FAILED: {e}", file=sys.stderr)
        return 1
    removed = prune(backup_dir, keep_days, new_archive=archive)
    size_mb = archive.stat().st_size / 1_000_000
    print(f"backup ok: {archive} ({size_mb:.1f} MB); pruned {len(removed)} older than {keep_days} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
