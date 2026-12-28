from .helpers import category_ids, get_receipt, read_draft, save


def cola(client, **changes):
    return {"raw_name": "COCA COLA 0,5L", "clean_name": "Coca-Cola", "line_total": 1.39,
            "category_id": category_ids(client)["Other"], **changes}


def save_item(client, item):
    return save(client, {"store": "Konzum", "date": "2026-09-25", "total": 1.39, "items": [item]})


def add_cola_rule(client, clean_name="Cola"):
    drinks = category_ids(client)["Drinks"]
    response = client.post("/api/rules", json={"pattern": "cola", "category_id": drinks, "clean_name": clean_name})
    assert response.status_code == 200, response.text
    return response.json()


def first_item(client, receipt):
    item = get_receipt(client, receipt["id"])["items"][0]
    return item["clean_name"], item["category"]


def test_typed_name_survives_an_existing_rule_but_still_gets_its_category(client):
    add_cola_rule(client)
    receipt = save_item(client, cola(client, clean_name="Party cola", name_source="manual"))
    assert first_item(client, receipt) == ("Party cola", "Drinks")


def test_typed_name_survives_a_rule_added_later(client):
    receipt = save_item(client, cola(client, clean_name="Party cola", name_source="manual"))
    add_cola_rule(client)
    assert first_item(client, receipt) == ("Party cola", "Drinks")


def test_name_typed_while_editing_a_saved_receipt_survives_later_rules(client):
    add_cola_rule(client)
    receipt = save_item(client, cola(client))
    receipt["items"][0].update(clean_name="Party cola", name_source="manual")
    assert client.put(f"/api/receipts/{receipt['id']}", json=receipt).json()["items"][0]["clean_name"] == "Party cola"
    add_cola_rule(client, "Soda")
    assert first_item(client, receipt)[0] == "Party cola"


def test_scanned_receipt_saved_untouched_still_follows_later_rules(client):
    rule = add_cola_rule(client)
    receipt = save(client, read_draft(client))
    assert first_item(client, receipt)[0] == "Cola"
    client.put(f"/api/receipts/{receipt['id']}", json=receipt)
    changed = {"pattern": "cola", "category_id": category_ids(client)["Drinks"], "clean_name": "Soda"}
    client.put(f"/api/rules/{rule['id']}", json=changed)
    assert first_item(client, receipt)[0] == "Soda"


def test_clearing_a_name_hands_it_back_to_the_rules(client):
    receipt = save_item(client, cola(client, clean_name=" ", name_source="manual"))
    assert first_item(client, receipt)[0] == "COCA COLA 0,5L"
    add_cola_rule(client)
    assert first_item(client, receipt)[0] == "Cola"
