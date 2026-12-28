import pytest

from .helpers import add_receipt, category_ids, get_receipt, read_draft, save


def add_rule(client, pattern, category, **extra):
    body = {"pattern": pattern, "category_id": category_ids(client)[category], **extra}
    response = client.post("/api/rules", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def save_item_in_other(client, raw_name, clean_name=None, **extra):
    item = {"raw_name": raw_name, "clean_name": clean_name or raw_name, "line_total": 1,
            "category_id": category_ids(client)["Other"], **extra}
    receipt = {"store": "Konzum", "date": "2026-09-01", "total": 1, "items": [item], "force": True}
    return save(client, receipt)["items"][0]


@pytest.mark.parametrize("pattern, is_regex, raw_name, clean_name, matches", [
    ("cola", False, "C.COLA ZERO 1,5L", "Zero", True),
    ("cola", False, "XYZ123", "Coca-Cola", True),
    ("cola", False, "PEPSI", "Pepsi", False),
    ("COLA", False, "c.cola", "Zero", True),
    ("ožujsko", False, "OŽUJSKO PIVO", "Pivo", True),
    ("(cola", False, "PICE (COLA)", "Pice", True),
    ("c.la", False, "COLA", "Cola", False),
    (r"\b(cola|pepsi)\b", True, "PEPSI MAX 2L", "Max", True),
    (r"\b(cola|pepsi)\b", True, "COLAGEN KREMA", "Krema", False),
])
def test_which_items_a_rule_matches(client, pattern, is_regex, raw_name, clean_name, matches):
    add_rule(client, pattern, "Drinks", is_regex=is_regex)
    item = save_item_in_other(client, raw_name, clean_name)
    assert (item["category"], item["category_source"]) == (("Drinks", "rule") if matches else ("Other", "ai"))
    assert item["clean_name"] == clean_name


def test_first_matching_rule_wins(client):
    add_rule(client, "cola zero", "Drinks", clean_name="Zero")
    add_rule(client, "cola", "Pantry")
    assert save_item_in_other(client, "COLA ZERO")["category"] == "Drinks"
    assert save_item_in_other(client, "COLA")["category"] == "Pantry"


def test_category_picked_by_hand_beats_rules(client):
    add_rule(client, "cola", "Drinks", clean_name="Cola")
    item = save_item_in_other(client, "COCA COLA 0,5L", category_source="manual")
    assert (item["clean_name"], item["category"], item["category_source"]) == ("COCA COLA 0,5L", "Other", "manual")


def test_new_rule_updates_new_and_saved_items(client):
    receipt = save(client, read_draft(client))
    by_hand = save_item_in_other(client, "POVRATNA NAKNADA", category_source="manual")
    assert "Bottle deposit" in [u["clean_name"] for u in client.get("/api/unsorted").json()]

    rule = add_rule(client, "povratna", "Drinks", clean_name="Deposit")
    assert rule["updated_items"] == 1
    deposit = next(i for i in get_receipt(client, receipt["id"])["items"] if i["raw_name"] == "POVRATNA NAKNADA")
    assert (deposit["category"], deposit["clean_name"], deposit["category_source"]) == ("Drinks", "Deposit", "rule")
    assert get_receipt(client, by_hand["receipt_id"])["items"] == [by_hand]
    assert "Bottle deposit" not in [u["clean_name"] for u in client.get("/api/unsorted").json()]
    [deposit] = [i for i in read_draft(client)["items"] if i["raw_name"] == "POVRATNA NAKNADA"]
    assert deposit["category_source"] == "rule"

    same = {"pattern": "povratna", "category_id": deposit["category_id"], "clean_name": "Deposit"}
    assert client.put(f"/api/rules/{rule['id']}", json=same).json()["updated_items"] == 0


def test_deleted_rule_stops_applying(client):
    rule = add_rule(client, "cola", "Drinks")
    assert [r["pattern"] for r in client.get("/api/rules").json()] == ["cola"]
    assert client.delete(f"/api/rules/{rule['id']}").status_code == 200
    assert client.get("/api/rules").json() == []
    assert save_item_in_other(client, "COLA")["category"] == "Other"


def test_deleting_a_rule_keeps_the_items_it_sorted_and_renamed(client):
    rule = add_rule(client, "cola", "Drinks", clean_name="Cola")
    item = save_item_in_other(client, "COCA COLA 0,5L")
    assert (item["clean_name"], item["category"]) == ("Cola", "Drinks")
    client.delete(f"/api/rules/{rule['id']}")
    assert get_receipt(client, item["receipt_id"])["items"] == [item]


@pytest.mark.parametrize("body, message", [
    ({"pattern": "   "}, "Pattern can't be empty."),
    ({"pattern": "(unclosed", "is_regex": True}, "Invalid regex"),
    ({"pattern": "x", "category_id": 9999}, "Unknown category."),
])
def test_bad_rules_are_refused(client, body, message):
    response = client.post("/api/rules", json={"category_id": 1, **body})
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert client.get("/api/rules").json() == []


def test_changing_a_deleted_rule_is_not_found(client):
    assert client.put("/api/rules/999", json={"pattern": "cola", "category_id": 1}).status_code == 404


def test_unsorted_lists_only_what_gemini_put_in_other(client):
    add_receipt(client, "2026-09-02", "Lidl", [
        ("Coca-Cola", 1.39, "Drinks"), ("Vrećica", 0.1, "Other"), ("vrećica", 0.2, "Other")])
    save_item_in_other(client, "POKLON", category_source="manual")
    [row] = client.get("/api/unsorted").json()
    assert (row["clean_name"].casefold(), row["lines"], row["total"]) == ("vrećica", 2, 0.3)
