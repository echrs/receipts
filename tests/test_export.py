import csv
import io
from datetime import date

import pytest

from .helpers import add_receipt


def rows(response):
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


@pytest.fixture
def saved(client, clock):
    clock.set(date(2026, 9, 25))
    new = add_receipt(client, "2026-09-25", "Lidl", [("Mlijeko", 1.19, "Other")])
    old = add_receipt(client, "2025-03-04", "Konzum Šibenik", [("Čokolada", 2.5, "Other"), ("Žito", 1.25, "Other", 2)])
    return str(old["id"]), str(new["id"])


@pytest.mark.parametrize("name", ["items", "receipts"])
def test_download_opens_in_excel(client, saved, name):
    response = client.get(f"/api/export/{name}.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == f'attachment; filename="receipts-{name}-2026-09-25.csv"'
    assert response.content.startswith(b"\xef\xbb\xbf")


def test_items_csv(client, saved):
    old, new = saved
    data = rows(client.get("/api/export/items.csv"))
    assert [r["receipt_id"] for r in data] == [old, old, new]
    first, second = data[0], data[1]
    item_id = first.pop("item_id")
    assert first == {
        "receipt_id": old, "date": "2025-03-04", "store": "Konzum Šibenik", "currency": "EUR", "receipt_total": "3.75",
        "item_name": "Čokolada", "raw_name": "ČOKOLADA", "quantity": "1.0", "unit_price": "2.5", "line_total": "2.5",
        "category": "Other", "category_source": "ai",
    }
    assert item_id != second["item_id"]
    assert (second["quantity"], second["unit_price"]) == ("2.0", "0.625")


def test_receipts_csv(client, saved):
    old, new = saved
    data = rows(client.get("/api/export/receipts.csv"))
    assert [r["receipt_id"] for r in data] == [old, new]
    assert data[0].pop("created_at")
    assert data[0] == {
        "receipt_id": old, "date": "2025-03-04", "store": "Konzum Šibenik", "currency": "EUR",
        "total": "3.75", "items_total": "3.75", "item_count": "2", "model": "",
    }


def test_receipt_without_items_counts_zero_items(client):
    add_receipt(client, "2026-09-25", "Lidl", [])
    [row] = rows(client.get("/api/export/receipts.csv"))
    assert (row["item_count"], row["items_total"]) == ("0", "0.0")


@pytest.mark.parametrize("path", ["/api/export/items.csv", "/api/export/receipts.csv"])
def test_export_only_includes_the_chosen_period(client, saved, path):
    old, new = saved

    def exported(query):
        return {r["receipt_id"] for r in rows(client.get(f"{path}?{query}"))}

    assert exported("period=this_month") == {new}
    assert exported("period=custom&start=2025-03-01&end=2025-03-31") == {old}
    assert exported("period=all") == {old, new}
    assert client.get(f"{path}?period=custom").status_code == 400


def test_export_without_receipts_has_no_rows(client):
    response = client.get("/api/export/items.csv")
    assert response.status_code == 200
    assert rows(response) == []
