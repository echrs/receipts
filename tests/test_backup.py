import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .helpers import ROOT, add_receipt, get_receipt, read_draft, save


@pytest.fixture
def start_in(monkeypatch):
    def start(folder):
        monkeypatch.setenv("RECEIPTS_DATA_DIR", str(folder))
        return TestClient(create_app())

    return start


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture
def backup(tmp_path, data):
    def run(**settings):
        env = {**os.environ, "RECEIPTS_DATA_DIR": str(data), "BACKUP_DIR": str(tmp_path / "backups"), **settings}
        return subprocess.run([sys.executable, ROOT / "deploy" / "backup.py"], env=env, capture_output=True, text=True)

    return run


def test_restored_backup_has_everything(start_in, data, backup, tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "1")
    app = start_in(data)
    receipt = save(app, read_draft(app))
    (data / ".env").write_text("GEMINI_API_KEY=secret\n")
    in_use = sqlite3.connect(data / "receipts.db")
    in_use.execute("SELECT * FROM receipts").fetchone()

    result = backup()
    in_use.close()
    assert result.returncode == 0, result.stderr
    [archive] = (tmp_path / "backups").iterdir()
    assert result.stdout.startswith(f"backup ok: {archive}")
    assert re.fullmatch(r"receipts-\d{4}-\d\d-\d\d_\d{6}\.tar\.gz", archive.name)
    assert oct(archive.stat().st_mode & 0o777) == "0o600"

    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "restore", filter="data")
    restored = tmp_path / "restore" / "receipts"
    assert (restored / ".env").read_text() == "GEMINI_API_KEY=secret\n"
    (restored / ".env").unlink()
    app = start_in(restored)
    assert get_receipt(app, receipt["id"]) == receipt
    assert app.get(f"/photos/{receipt['photo']}").content == (data / "photos" / receipt["photo"]).read_bytes()


def test_missing_database_fails(backup, tmp_path):
    result = backup()
    assert result.returncode == 1
    assert "backup FAILED: no database" in result.stderr


def test_damaged_database_fails_and_leaves_no_archive(start_in, data, backup, tmp_path):
    app = start_in(data)
    for n in range(40):
        add_receipt(app, "2026-09-01", f"Store {n}", [("Kruh " * 40, 1, "Pantry")])
    content = bytearray((data / "receipts.db").read_bytes())
    content[-8192:] = b"\xff" * 8192
    (data / "receipts.db").write_bytes(content)
    result = backup()
    assert result.returncode == 1
    assert "backup FAILED" in result.stderr
    assert list((tmp_path / "backups").iterdir()) == []


@pytest.mark.parametrize("keep_days, left", [("14", {"13 days", "notes"}), ("0", {"notes"})])
def test_old_backups_are_pruned_but_never_the_new_one(start_in, data, backup, tmp_path, keep_days, left):
    start_in(data)
    folder = tmp_path / "backups"
    folder.mkdir()
    files = {
        "13 days": ("receipts-2026-09-20_033000.tar.gz", 13),
        "15 days": ("receipts-2026-09-01_033000.tar.gz", 15),
        "unfinished": ("receipts-2026-09-02_033000.tar.gz.partial", 15),
        "notes": ("receipts-notes.txt", 100),
    }
    for name, age in files.values():
        (folder / name).write_text("x")
        os.utime(folder / name, (time.time() - age * 86400,) * 2)
    before = set(folder.iterdir())

    result = backup(BACKUP_KEEP_DAYS=keep_days)
    assert f"pruned {len(files) - len(left)} older than {keep_days} days" in result.stdout
    assert {name for name, (file, _) in files.items() if (folder / file).exists()} == left
    assert len(set(folder.iterdir()) - before) == 1
