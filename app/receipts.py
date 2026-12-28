import sqlite3
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import db, pending, rules

HALF_A_CENT = 0.005


class InvalidReceipt(ValueError):
    pass


class ItemIn(BaseModel):
    raw_name: str = Field(min_length=1)
    clean_name: str = ""
    quantity: float = 1
    unit_price: float | None = None
    line_total: float
    category_id: int
    category_source: Literal["ai", "rule", "manual"] = "ai"
    name_source: Literal["auto", "manual"] = "auto"


class ReceiptIn(BaseModel):
    store: str = ""
    date: date
    total: float
    currency: str = "EUR"
    photo: str | None = None
    model: str | None = None
    items: list[ItemIn]
    force: bool = False


def list_all(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.store, r.date, r.total, r.currency, r.photo, COUNT(i.id) AS lines,
                  COALESCE(SUM(i.line_total), 0) AS items_total
           FROM receipts r LEFT JOIN items i ON i.receipt_id = r.id
           GROUP BY r.id ORDER BY r.date DESC, r.id DESC"""
    ).fetchall()
    return [dict(r, items_total=round(r["items_total"], 2)) for r in rows]


def get(conn: sqlite3.Connection, receipt_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if not row:
        return None
    items = conn.execute(
        """SELECT i.*, c.name AS category FROM items i JOIN categories c ON c.id = i.category_id
           WHERE receipt_id = ? ORDER BY i.id""",
        (receipt_id,),
    ).fetchall()
    receipt: dict[str, Any] = dict(row, items=[dict(i) for i in items])
    receipt["photos"] = db.photo_list(receipt["photo"], receipt.pop("extra_photos"))
    return receipt


def find_duplicate(conn: sqlite3.Connection, store: str, date_: str, total: float) -> int | None:
    row = conn.execute(
        "SELECT id FROM receipts WHERE fold(store) = fold(?) AND date = ? AND ABS(total - ?) < ?",
        (store, date_, total, HALF_A_CENT),
    ).fetchone()
    return row["id"] if row else None


def find_id_by_any_photo(conn: sqlite3.Connection, photo: str) -> int | None:
    rows = conn.execute("SELECT id, photo, extra_photos FROM receipts WHERE photo IS NOT NULL").fetchall()
    return next((row["id"] for row in rows if photo in db.photo_list(row["photo"], row["extra_photos"])), None)


def create(conn: sqlite3.Connection, receipt: ReceiptIn, photos: list[str]) -> int:
    try:
        receipt_id = db.insert_returning_id(
            conn,
            """INSERT INTO receipts (store, date, total, currency, photo, extra_photos, model)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (*_values(receipt), photos[0] if photos else None, db.extra_photos_json(photos), receipt.model),
        )
        _write_items(conn, receipt_id, receipt.items)
        if photos:
            pending.delete_without_commit(conn, first_photo=photos[0])
        conn.commit()
    except sqlite3.IntegrityError as e:
        conn.rollback()
        raise InvalidReceipt(f"Invalid receipt data: {e}") from e
    return receipt_id


def update(conn: sqlite3.Connection, receipt_id: int, receipt: ReceiptIn) -> None:
    try:
        conn.execute(
            "UPDATE receipts SET store = ?, date = ?, total = ?, currency = ? WHERE id = ?",
            (*_values(receipt), receipt_id),
        )
        conn.execute("DELETE FROM items WHERE receipt_id = ?", (receipt_id,))
        _write_items(conn, receipt_id, receipt.items)
        conn.commit()
    except sqlite3.IntegrityError as e:
        conn.rollback()
        raise InvalidReceipt(f"Invalid receipt data: {e}") from e


def delete(conn: sqlite3.Connection, receipt_id: int) -> None:
    conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    conn.commit()


def _values(receipt: ReceiptIn) -> tuple:
    return receipt.store.strip(), receipt.date.isoformat(), round(receipt.total, 2), receipt.currency.upper()[:3]


def _write_items(conn: sqlite3.Connection, receipt_id: int, items: list[ItemIn]) -> None:
    active_rules = rules.load(conn)
    for item in items:
        data = item.model_dump()
        data["clean_name"] = item.clean_name.strip()
        if not data["clean_name"]:
            data.update(clean_name=item.raw_name, name_source="auto")
        data = rules.apply_to_item(active_rules, data)
        conn.execute(
            """INSERT INTO items (receipt_id, raw_name, clean_name, quantity, unit_price, line_total,
                                  category_id, category_source, name_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (receipt_id, data["raw_name"].strip(), data["clean_name"], data["quantity"], data["unit_price"],
             round(data["line_total"], 2), data["category_id"], data["category_source"], data["name_source"]),
        )
