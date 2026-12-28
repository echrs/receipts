import sqlite3
from datetime import timedelta

import pytest

from .helpers import PHOTO, category_ids, get_receipt, pending_scans, read_draft, save

FIRST_VERSION_DATABASE = """
CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, position INTEGER NOT NULL);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY, store TEXT NOT NULL DEFAULT '', date TEXT NOT NULL, total REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR', photo TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE items (
    id INTEGER PRIMARY KEY, receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    raw_name TEXT NOT NULL, clean_name TEXT NOT NULL, quantity REAL NOT NULL DEFAULT 1, unit_price REAL,
    line_total REAL NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id),
    category_source TEXT NOT NULL DEFAULT 'ai' CHECK (category_source IN ('ai', 'rule', 'manual')));
CREATE TABLE pending (
    id INTEGER PRIMARY KEY, photo TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'failed', 'ready')),
    draft TEXT, last_error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now')));

INSERT INTO categories VALUES (1, 'Drinks', 0), (2, 'Pantry', 1), (3, 'Other', 2);
INSERT INTO receipts (id, store, date, total, photo) VALUES
    (1, 'Konzum', '2026-09-25', 2.88, 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg');
INSERT INTO items (receipt_id, raw_name, clean_name, line_total, category_id, category_source) VALUES
    (1, 'COCA COLA 0,5L', 'Coca-Cola', 1.39, 3, 'ai'), (1, 'COLA ZERO', 'Zero', 1.49, 2, 'manual');
INSERT INTO pending (photo, status) VALUES ('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.jpg', 'queued');
"""


@pytest.fixture
def upgraded_and_restarted(tmp_path, start_app):
    old = sqlite3.connect(tmp_path / "receipts.db")
    old.executescript(FIRST_VERSION_DATABASE)
    old.close()
    start_app()
    return start_app()


def test_old_receipts_and_scans_are_kept(upgraded_and_restarted):
    receipt = get_receipt(upgraded_and_restarted, 1)
    assert (receipt["store"], receipt["total"], receipt["photos"]) == ("Konzum", 2.88, ["a" * 32 + ".jpg"])
    assert [i["clean_name"] for i in receipt["items"]] == ["Coca-Cola", "Zero"]
    assert [e["photos"] for e in pending_scans(upgraded_and_restarted)] == [["b" * 32 + ".jpg"]]
    assert list(category_ids(upgraded_and_restarted)) == ["Drinks", "Pantry", "Other"]


def test_old_photos_are_cleaned_up(upgraded_and_restarted, start_app, clock):
    clock.set(clock.now + timedelta(days=91))
    start_app()
    receipt = get_receipt(upgraded_and_restarted, 1)
    assert (receipt["photo"], receipt["photo_deleted_after_days"]) == (None, 90)
    assert receipt["photo_deleted_at"]


def test_old_items_follow_rules_and_accept_typed_names(upgraded_and_restarted):
    rule = {"pattern": "cola", "category_id": 1, "clean_name": "Cola"}
    assert upgraded_and_restarted.post("/api/rules", json=rule).json()["updated_items"] == 1
    receipt = get_receipt(upgraded_and_restarted, 1)
    assert [(i["clean_name"], i["category"]) for i in receipt["items"]] == [("Cola", "Drinks"), ("Zero", "Pantry")]

    receipt["items"][0].update(clean_name="Party cola", name_source="manual")
    upgraded_and_restarted.put("/api/receipts/1", json=receipt)
    upgraded_and_restarted.post("/api/rules", json=dict(rule, clean_name="Soda"))
    assert get_receipt(upgraded_and_restarted, 1)["items"][0]["clean_name"] == "Party cola"


def test_new_scans_can_be_saved(upgraded_and_restarted, monkeypatch):
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "1")
    draft = read_draft(upgraded_and_restarted, PHOTO, PHOTO)
    receipt = save(upgraded_and_restarted, draft)
    assert (receipt["photos"], receipt["model"]) == (draft["photos"], "fake")
