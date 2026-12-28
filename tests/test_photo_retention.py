import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from .helpers import PHOTO, ROOT, get_receipt, pending_scans, read_draft, save, scan

LONG_AGO = "2020-01-01"


@pytest.fixture
def saved(client):
    return lambda photos=1: save(client, read_draft(client, *[PHOTO] * photos), date=LONG_AGO, force=True)


@pytest.fixture
def restart_after(start_app, clock):
    def restart(receipt, **age):
        clock.set(datetime.fromisoformat(receipt["created_at"]) + timedelta(**age))
        start_app()

    return restart


@pytest.fixture
def edit_database(client, tmp_path):
    def edit(sql, *values):
        conn = sqlite3.connect(tmp_path / "receipts.db")
        with conn:
            conn.execute(sql, values)
        conn.close()

    return edit


def make_undeletable(path):
    path.unlink()
    path.mkdir()


def make_deletable(path):
    path.rmdir()
    path.write_bytes(PHOTO)


@pytest.mark.parametrize("setting, days", [(None, 90), ("", 90), ("30", 30), ("-5", 90), ("soon", 90)])
def test_photos_go_after_the_set_number_of_days(
        client, monkeypatch, saved, restart_after, clock, photo_files, setting, days):
    if setting is not None:
        monkeypatch.setenv("PHOTO_RETENTION_DAYS", setting)
    receipt = saved(photos=3)
    restart_after(receipt, days=days, seconds=-1)
    assert get_receipt(client, receipt["id"]) == receipt
    assert photo_files() == set(receipt["photos"])

    restart_after(receipt, days=days)
    after = get_receipt(client, receipt["id"])
    assert (after["photo"], after["photos"], after["photo_deleted_after_days"]) == (None, [], days)
    assert after["photo_deleted_at"] == clock.now.strftime("%Y-%m-%d %H:%M:%S")
    assert photo_files() == set()


@pytest.mark.parametrize("setting", ["never", " NEVER "])
def test_never_keeps_photos(client, monkeypatch, saved, restart_after, photo_files, setting):
    monkeypatch.setenv("PHOTO_RETENTION_DAYS", setting)
    receipt = saved()
    restart_after(receipt, days=3650)
    assert get_receipt(client, receipt["id"])["photo"] == receipt["photo"]
    assert photo_files() == {receipt["photo"]}


def test_zero_deletes_as_soon_as_the_receipt_is_saved(client, monkeypatch, saved, photo_files):
    monkeypatch.setenv("PHOTO_RETENTION_DAYS", "0")
    waiting = scan(client, PHOTO, PHOTO, later=True).json()["pending_id"]
    receipt = saved()
    assert (receipt["photo"], receipt["photo_deleted_after_days"]) == (None, 0)
    [entry] = pending_scans(client)
    assert entry["id"] == waiting
    assert photo_files() == set(entry["photos"])


def test_photo_that_is_already_gone_counts_as_deleted(client, tmp_path, saved, restart_after):
    receipt = saved()
    (tmp_path / "photos" / receipt["photo"]).unlink()
    restart_after(receipt, days=100)
    assert get_receipt(client, receipt["id"])["photo_deleted_after_days"] == 90


@pytest.mark.parametrize("photos, stuck", [(1, 0), (3, 0), (3, 1)])
def test_photo_that_cannot_be_deleted_is_kept_and_tried_again(
        client, tmp_path, saved, restart_after, photo_files, photos, stuck):
    receipt = saved(photos)
    stuck_photo = receipt["photos"][stuck]
    make_undeletable(tmp_path / "photos" / stuck_photo)
    restart_after(receipt, days=100)
    after = get_receipt(client, receipt["id"])
    assert (after["photos"], after["photo_deleted_at"]) == ([stuck_photo], None)
    assert photo_files() == {stuck_photo}

    make_deletable(tmp_path / "photos" / stuck_photo)
    restart_after(receipt, days=101)
    assert get_receipt(client, receipt["id"])["photo_deleted_after_days"] == 90
    assert photo_files() == set()


def test_only_photos_in_the_photos_folder_are_deleted(client, tmp_path, saved, restart_after, edit_database):
    outside = tmp_path / "keep.jpg"
    outside.write_bytes(b"precious")
    notes = tmp_path / "photos" / "notes.txt"
    notes.write_bytes(b"precious")
    elsewhere, not_a_photo, link = saved(), saved(), saved()
    edit_database("UPDATE receipts SET photo = '../keep.jpg' WHERE id = ?", elsewhere["id"])
    edit_database("UPDATE receipts SET photo = 'notes.txt' WHERE id = ?", not_a_photo["id"])
    (tmp_path / "photos" / link["photo"]).unlink()
    (tmp_path / "photos" / link["photo"]).symlink_to(outside)
    restart_after(link, days=100)
    assert outside.read_bytes() == notes.read_bytes() == b"precious"
    assert get_receipt(client, elsewhere["id"])["photo"] == "../keep.jpg"
    assert get_receipt(client, link["id"])["photo"] == link["photo"]


def test_photo_shared_by_a_receipt_and_a_waiting_scan_is_kept(client, saved, restart_after, edit_database, photo_files):
    receipt = saved()
    edit_database("INSERT INTO pending (photo, status) VALUES (?, 'queued')", receipt["photo"])
    restart_after(receipt, days=365)
    assert photo_files() == {receipt["photo"]}
    [entry] = pending_scans(client)
    client.delete(f"/api/pending/{entry['id']}")
    assert photo_files() == {receipt["photo"]}


def test_nightly_job_deletes_only_expired_photos(client, tmp_path, saved, photo_files):
    receipt = saved(photos=2)

    def run(days):
        env = {**os.environ, "RECEIPTS_DATA_DIR": str(tmp_path), "PHOTO_RETENTION_DAYS": days}
        command = [sys.executable, "-m", "app.photos"]
        return subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout

    assert "deleted 0 receipt photos (older than 30 days)" in run("30")
    assert "deleted 0 receipt photos (kept forever)" in run("never")
    assert photo_files() == set(receipt["photos"])
    assert "deleted 2 receipt photos" in run("0")
    assert photo_files() == set()
    assert get_receipt(client, receipt["id"])["photo"] is None
