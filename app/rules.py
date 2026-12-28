import re
import sqlite3

from .db import insert_returning_id


class InvalidRule(ValueError):
    pass


class NotFound(LookupError):
    pass


def validate(pattern: str, is_regex: bool) -> None:
    if not pattern.strip():
        raise InvalidRule("Pattern can't be empty.")
    if is_regex:
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            raise InvalidRule(f"Invalid regex: {e}") from e


def matches(rule, *names: str) -> bool:
    pattern = rule["pattern"]
    if rule["is_regex"]:
        try:
            rx = re.compile(pattern, re.IGNORECASE)
        except re.error:
            return False
        return any(rx.search(n or "") for n in names)
    needle = pattern.strip().casefold()
    return any(needle in (n or "").casefold() for n in names)


def first_match(rules, raw_name: str, clean_name: str):
    return next((r for r in rules if matches(r, raw_name, clean_name)), None)


def load(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.pattern, r.is_regex, r.category_id, r.clean_name, c.name AS category
           FROM rules r JOIN categories c ON c.id = r.category_id ORDER BY r.id"""
    ).fetchall()
    return [dict(r) for r in rows]


def apply_to_item(rules, item: dict) -> dict:
    if item.get("category_source") == "manual":
        return item
    rule = first_match(rules, item["raw_name"], item["clean_name"])
    if not rule:
        return item
    updated = dict(item, category_id=rule["category_id"], category_source="rule")
    if rule["clean_name"] and item.get("name_source") != "manual":
        updated["clean_name"] = rule["clean_name"]
    return updated


def reapply_all(conn: sqlite3.Connection) -> int:
    rules = load(conn)
    rows = conn.execute(
        """SELECT id, raw_name, clean_name, category_id, category_source, name_source
           FROM items WHERE category_source != 'manual'"""
    ).fetchall()
    changed = 0
    for row in rows:
        item = dict(row)
        updated = apply_to_item(rules, item)
        if updated != item:
            conn.execute(
                "UPDATE items SET category_id = ?, clean_name = ?, category_source = ? WHERE id = ?",
                (updated["category_id"], updated["clean_name"], updated["category_source"], item["id"]),
            )
            changed += 1
    conn.commit()
    return changed


def save(
    conn: sqlite3.Connection,
    rule_id: int | None,
    pattern: str,
    is_regex: bool,
    category_id: int,
    clean_name: str | None,
) -> int:
    validate(pattern, is_regex)
    values = (pattern.strip(), int(is_regex), category_id, (clean_name or "").strip() or None)
    try:
        if rule_id is None:
            rule_id = insert_returning_id(
                conn, "INSERT INTO rules (pattern, is_regex, category_id, clean_name) VALUES (?, ?, ?, ?)", values
            )
        elif not conn.execute(
            "UPDATE rules SET pattern = ?, is_regex = ?, category_id = ?, clean_name = ? WHERE id = ?",
            (*values, rule_id),
        ).rowcount:
            raise NotFound(rule_id)
        conn.commit()
    except sqlite3.IntegrityError as e:
        conn.rollback()
        raise InvalidRule("Unknown category.") from e
    return rule_id


def delete(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
    conn.commit()
