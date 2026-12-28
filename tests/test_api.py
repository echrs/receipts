from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx
import pytest

from .helpers import PHOTO, get_receipt, pending_scans, read_draft, real_server, save, scan

MAX_UPLOAD_BYTES = 30 * 1024 * 1024


def test_scan_save_and_overview(client, clock):
    clock.set(date(2026, 9, 25))
    result = scan(client).json()
    draft = result["draft"]
    assert result["duplicate_id"] is None
    assert (draft["store"], draft["date"], draft["total"], draft["model"]) == ("Konzum", "2026-09-25", 26.23, "fake")
    assert client.get(f"/photos/{draft['photo']}").status_code == 200

    receipt = save(client, draft)
    assert (receipt["store"], receipt["date"]) == ("Konzum", "2026-09-25")
    assert (receipt["total"], receipt["model"]) == (26.23, "fake")
    cola, *_, discount = receipt["items"]
    assert (cola["clean_name"], cola["category"], cola["category_source"]) == ("Coca-Cola", "Drinks", "ai")
    assert (discount["line_total"], discount["category"]) == (-0.5, "Other")

    [listed] = client.get("/api/receipts").json()
    assert (listed["id"], listed["lines"], listed["items_total"]) == (receipt["id"], 10, 26.23)
    overview = client.get("/api/overview?period=this_month").json()
    assert (overview["total"], overview["receipts"]) == (26.23, 1)
    assert client.get("/api/search?q=cola&period=all").json()["total"] == 5.07


def test_upload_of_exactly_the_maximum_size_is_accepted(client):
    assert scan(client, PHOTO.ljust(MAX_UPLOAD_BYTES, b"\0")).status_code == 200


def test_oversized_upload_is_refused(client, photo_files):
    response = scan(client, b"x" * (MAX_UPLOAD_BYTES + 1))
    assert response.status_code == 413
    assert "max 30 MB" in response.json()["detail"]
    assert photo_files() == set()


def test_same_store_date_and_total_needs_confirmation(client):
    first = save(client, read_draft(client))
    second = scan(client).json()
    assert second["duplicate_id"] == first["id"]
    draft = dict(second["draft"], store="KONZUM")
    blocked = client.post("/api/receipts", json=draft)
    assert blocked.status_code == 409
    assert blocked.json()["duplicate_id"] == first["id"]
    save(client, draft, force=True)
    save(client, read_draft(client), total=26.24)


def test_saving_a_scan_again_points_to_the_receipt_it_became(client):
    draft = read_draft(client)
    first = save(client, draft)
    again = client.post("/api/receipts", json=draft)
    assert (again.status_code, again.json()["receipt_id"]) == (409, first["id"])
    assert [r["id"] for r in client.get("/api/receipts").json()] == [first["id"]]


def test_saving_one_scan_many_times_at_once_makes_one_receipt(tmp_path):
    settings = {"RECEIPTS_DATA_DIR": str(tmp_path), "RECEIPTS_FAKE_EXTRACT": "1"}
    with real_server(tmp_path / "server.log", **settings) as url, httpx.Client(base_url=url, timeout=30) as app:
        for _ in range(5):
            draft = read_draft(app)
            with ThreadPoolExecutor(6) as pool:
                answers = list(pool.map(
                    lambda _, draft=draft: httpx.post(f"{url}/api/receipts", json={**draft, "force": True}, timeout=30),
                    range(6)))
            [saved] = [a.json()["id"] for a in answers if a.status_code == 200]
            refused = [(a.status_code, a.json()["receipt_id"]) for a in answers if a.status_code != 200]
            assert refused == [(409, saved)] * 5
        assert len(app.get("/api/receipts").json()) == 5
        assert pending_scans(app) == []


def test_edit_and_delete_receipt(client, photo_files):
    draft = read_draft(client)
    url = f"/api/receipts/{save(client, draft)['id']}"
    edited = dict(draft, store="Lidl", total=5, items=[dict(draft["items"][0], line_total=5, category_source="manual")])
    body = client.put(url, json=edited).json()
    assert (body["store"], body["total"], [i["line_total"] for i in body["items"]]) == ("Lidl", 5, [5])
    assert client.get(url).json() == body
    assert body["photo"] == draft["photo"]
    assert client.delete(url).status_code == 200
    assert client.get(url).status_code == 404
    assert photo_files() == set()


@pytest.mark.parametrize("change", [{"category_id": 9999}, {"category_id": 9999, "category_source": "manual"}])
def test_bad_edit_changes_nothing(client, change):
    receipt = save(client, read_draft(client))
    bad = dict(receipt, store="Lidl", items=[dict(receipt["items"][0], **change)])
    assert client.put(f"/api/receipts/{receipt['id']}", json=bad).status_code == 400
    assert get_receipt(client, receipt["id"]) == receipt


def test_photo_names_from_outside_are_refused(client):
    body = {"date": "2026-09-01", "total": 1, "items": [], "photo": "../receipts.db"}
    assert client.post("/api/receipts", json=body).status_code == 400


def test_page_is_always_checked_for_updates(client):
    for path in ("/", "/static/app.js"):
        response = client.get(path)
        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache")
