import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SEED_CATEGORIES = [
    "Drinks",
    "Alcohol",
    "Sweets & snacks",
    "Dairy",
    "Meat & fish",
    "Bread & bakery",
    "Fruit & veg",
    "Pantry",
    "Frozen",
    "Household & cleaning",
    "Personal care",
    "Baby",
    "Pets",
    "Other",
]

NAME_SOURCE_COLUMN = "TEXT NOT NULL DEFAULT 'auto' CHECK (name_source IN ('auto', 'manual'))"

RECEIPT_COLUMNS_ADDED_LATER = {
    "model": "TEXT",
    "photo_deleted_at": "TEXT",
    "photo_deleted_after_days": "INTEGER",
    "extra_photos": "TEXT",
}

ITEM_COLUMNS_ADDED_LATER = {
    "name_source": NAME_SOURCE_COLUMN,
}

PENDING_COLUMNS_ADDED_LATER = {
    "extra_photos": "TEXT",
}

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    store TEXT NOT NULL DEFAULT '',
    date TEXT NOT NULL,
    total REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    photo TEXT,
    photo_deleted_at TEXT,
    photo_deleted_after_days INTEGER,
    extra_photos TEXT,
    model TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    raw_name TEXT NOT NULL,
    clean_name TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 1,
    unit_price REAL,
    line_total REAL NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    category_source TEXT NOT NULL DEFAULT 'ai'
        CHECK (category_source IN ('ai', 'rule', 'manual')),
    name_source {NAME_SOURCE_COLUMN}
);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL,
    is_regex INTEGER NOT NULL DEFAULT 0,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    clean_name TEXT
);
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY,
    photo TEXT NOT NULL UNIQUE,
    extra_photos TEXT,
    status TEXT NOT NULL CHECK (status IN ('queued', 'failed', 'ready')),
    draft TEXT,
    last_error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_receipts_date ON receipts(date);
CREATE INDEX IF NOT EXISTS idx_items_receipt ON items(receipt_id);
"""


def _fold(value):
    return value.casefold() if value else ""


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("fold", 1, _fold, deterministic=True)
    return conn


@contextmanager
def write_lock(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.rollback()


def photo_list(photo: str | None, extra_photos: str | None) -> list[str]:
    if not photo:
        return []
    return [photo] + (json.loads(extra_photos) if extra_photos else [])


def extra_photos_json(names: list[str]) -> str | None:
    return json.dumps(names[1:]) if len(names) > 1 else None


def _add_missing_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for column, definition in columns.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _add_missing_columns(conn, "receipts", RECEIPT_COLUMNS_ADDED_LATER)
    _add_missing_columns(conn, "items", ITEM_COLUMNS_ADDED_LATER)
    _add_missing_columns(conn, "pending", PENDING_COLUMNS_ADDED_LATER)
    if not conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
        conn.executemany(
            "INSERT INTO categories (name, position) VALUES (?, ?)",
            [(name, i) for i, name in enumerate(SEED_CATEGORIES)],
        )
    conn.commit()


def insert_returning_id(conn: sqlite3.Connection, sql: str, values: tuple) -> int:
    row_id = conn.execute(sql, values).lastrowid
    assert row_id is not None
    return row_id


def categories(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT id, name FROM categories ORDER BY position").fetchall()
    return [dict(r) for r in rows]
