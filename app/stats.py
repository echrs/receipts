import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

MAX_SEARCH_ITEMS = 200


@dataclass(frozen=True)
class Period:
    start: date | None
    end: date | None
    prev_start: date | None = None
    prev_end: date | None = None


def _clamp_day(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _month_before(d: date) -> tuple[int, int]:
    return (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)


def period_range(key: str, today: date, start: date | None = None, end: date | None = None) -> Period:
    if key == "this_month":
        year, month = _month_before(today)
        return Period(today.replace(day=1), today, date(year, month, 1), _clamp_day(year, month, today.day))
    if key == "prev_month":
        end_ = today.replace(day=1) - timedelta(days=1)
        start_ = end_.replace(day=1)
        prev_end = start_ - timedelta(days=1)
        return Period(start_, end_, prev_end.replace(day=1), prev_end)
    if key == "this_year":
        return Period(
            date(today.year, 1, 1), today,
            date(today.year - 1, 1, 1), _clamp_day(today.year - 1, today.month, today.day),
        )
    if key == "custom":
        if not start or not end:
            raise ValueError("Custom period needs a start and end date.")
        if start > end:
            start, end = end, start
        length = (end - start).days + 1
        prev_end = start - timedelta(days=1)
        return Period(start, end, prev_end - timedelta(days=length - 1), prev_end)
    if key == "all":
        return Period(None, None)
    raise ValueError(f"Unknown period: {key}")


def _date_filter(start: date | None, end: date | None) -> tuple[str, list]:
    if start is None or end is None:
        return "1 = 1", []
    return "r.date BETWEEN ? AND ?", [start.isoformat(), end.isoformat()]


def _spent(conn, start, end) -> float:
    where, params = _date_filter(start, end)
    row = conn.execute(
        f"SELECT COALESCE(SUM(i.line_total), 0) FROM items i JOIN receipts r ON r.id = i.receipt_id WHERE {where}",
        params,
    ).fetchone()
    return round(row[0], 2)


def _receipt_count(conn, start, end) -> int:
    where, params = _date_filter(start, end)
    return conn.execute(f"SELECT COUNT(*) FROM receipts r WHERE {where}", params).fetchone()[0]


def _pct(part: float, whole: float) -> float:
    return round(part / whole * 100, 1) if whole > 0 else 0.0


def _months_between(first: str, last: str) -> list[str]:
    year, month = int(first[:4]), int(first[5:7])
    end_year, end_month = int(last[:4]), int(last[5:7])
    months = []
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def monthly(conn, period: Period, extra_where: str = "1 = 1", extra_params: list | None = None) -> list[dict]:
    where, params = _date_filter(period.start, period.end)
    rows = conn.execute(
        f"""SELECT substr(r.date, 1, 7) AS month, SUM(i.line_total) AS total
            FROM items i JOIN receipts r ON r.id = i.receipt_id
            WHERE {where} AND ({extra_where})
            GROUP BY month ORDER BY month""",
        params + (extra_params or []),
    ).fetchall()
    totals = {r["month"]: round(r["total"], 2) for r in rows}
    if period.start and period.end:
        first, last = period.start.isoformat(), period.end.isoformat()
    elif totals:
        first, last = min(totals), max(totals)
    else:
        return []
    return [{"month": m, "total": totals.get(m, 0.0)} for m in _months_between(first, last)]


def _top_products(conn, period: Period, extra_where: str, extra_params: list, limit: int) -> list[dict]:
    where, params = _date_filter(period.start, period.end)
    rows = conn.execute(
        f"""SELECT MAX(i.clean_name) AS name, SUM(i.line_total) AS total,
                   COUNT(*) AS times, SUM(i.quantity) AS quantity
            FROM items i JOIN receipts r ON r.id = i.receipt_id
            WHERE {where} AND i.line_total > 0 AND ({extra_where})
            GROUP BY fold(i.clean_name) ORDER BY total DESC LIMIT ?""",
        params + extra_params + [limit],
    ).fetchall()
    return [
        {"name": r["name"], "total": round(r["total"], 2), "times": r["times"], "quantity": round(r["quantity"], 3)}
        for r in rows
    ]


def overview(conn: sqlite3.Connection, period: Period) -> dict:
    total = _spent(conn, period.start, period.end)
    prev_total = _spent(conn, period.prev_start, period.prev_end) if period.prev_start else None
    where, params = _date_filter(period.start, period.end)
    rows = conn.execute(
        f"""SELECT c.id, c.name, SUM(i.line_total) AS total, COUNT(*) AS lines
            FROM items i JOIN receipts r ON r.id = i.receipt_id JOIN categories c ON c.id = i.category_id
            WHERE {where} GROUP BY c.id HAVING ROUND(SUM(i.line_total), 2) != 0 ORDER BY total DESC""",
        params,
    ).fetchall()
    return {
        "start": period.start.isoformat() if period.start else None,
        "end": period.end.isoformat() if period.end else None,
        "total": total,
        "receipts": _receipt_count(conn, period.start, period.end),
        "prev_total": prev_total,
        "change_pct": round((total - prev_total) / prev_total * 100, 1) if prev_total else None,
        "categories": [
            {
                "id": r["id"],
                "name": r["name"],
                "total": round(r["total"], 2),
                "lines": r["lines"],
                "pct": _pct(r["total"], total),
            }
            for r in rows
        ],
        "top_products": _top_products(conn, period, "1 = 1", [], limit=10),
    }


def category_detail(conn: sqlite3.Connection, category_id: int, period: Period) -> dict | None:
    category = conn.execute("SELECT id, name FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not category:
        return None
    where, params = _date_filter(period.start, period.end)
    total = conn.execute(
        f"""SELECT COALESCE(SUM(i.line_total), 0) FROM items i JOIN receipts r ON r.id = i.receipt_id
            WHERE {where} AND i.category_id = ?""",
        params + [category_id],
    ).fetchone()[0]
    return {
        "id": category["id"],
        "name": category["name"],
        "total": round(total, 2),
        "share_pct": _pct(total, _spent(conn, period.start, period.end)),
        "products": _top_products(conn, period, "i.category_id = ?", [category_id], limit=50),
        "monthly": monthly(conn, period, "i.category_id = ?", [category_id]),
    }


def _like_pattern(query: str) -> str:
    escaped = query.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search(conn: sqlite3.Connection, query: str, period: Period) -> dict:
    query = query.strip()
    if not query:
        return {"query": "", "total": 0.0, "lines": 0, "quantity": 0.0, "monthly": [], "items": []}
    match = "(fold(i.raw_name) LIKE ? ESCAPE '\\' OR fold(i.clean_name) LIKE ? ESCAPE '\\')"
    like = _like_pattern(query)
    where, params = _date_filter(period.start, period.end)
    rows = conn.execute(
        f"""SELECT i.id, i.receipt_id, r.date, r.store, i.raw_name, i.clean_name, i.quantity,
                   i.line_total, c.name AS category
            FROM items i JOIN receipts r ON r.id = i.receipt_id JOIN categories c ON c.id = i.category_id
            WHERE {where} AND {match} ORDER BY r.date DESC, i.id""",
        params + [like, like],
    ).fetchall()
    items = [dict(r) for r in rows]
    return {
        "query": query,
        "total": round(sum(i["line_total"] for i in items), 2),
        "lines": len(items),
        "quantity": round(sum(i["quantity"] for i in items), 3),
        "monthly": monthly(conn, period, match, [like, like]),
        "items": items[:MAX_SEARCH_ITEMS],
    }


def unsorted(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT MAX(i.clean_name) AS clean_name, MAX(i.raw_name) AS raw_name,
                  COUNT(*) AS lines, SUM(i.line_total) AS total
           FROM items i JOIN categories c ON c.id = i.category_id
           WHERE c.name = 'Other' AND i.category_source = 'ai'
           GROUP BY fold(i.clean_name) ORDER BY total DESC"""
    ).fetchall()
    return [dict(r, total=round(r["total"], 2)) for r in rows]


def export_items(conn: sqlite3.Connection, period: Period) -> sqlite3.Cursor:
    where, params = _date_filter(period.start, period.end)
    return conn.execute(
        f"""SELECT r.id AS receipt_id, r.date, r.store, r.currency, r.total AS receipt_total,
                   i.id AS item_id, i.clean_name AS item_name, i.raw_name,
                   i.quantity, i.unit_price, i.line_total, c.name AS category, i.category_source
            FROM items i JOIN receipts r ON r.id = i.receipt_id LEFT JOIN categories c ON c.id = i.category_id
            WHERE {where} ORDER BY r.date, r.id, i.id""",
        params,
    )


def export_receipts(conn: sqlite3.Connection, period: Period) -> sqlite3.Cursor:
    where, params = _date_filter(period.start, period.end)
    return conn.execute(
        f"""SELECT r.id AS receipt_id, r.date, r.store, r.currency, r.total,
                   ROUND(COALESCE(SUM(i.line_total), 0), 2) AS items_total,
                   COUNT(i.id) AS item_count, r.model, r.created_at
            FROM receipts r LEFT JOIN items i ON i.receipt_id = r.id
            WHERE {where} GROUP BY r.id ORDER BY r.date, r.id""",
        params,
    )
