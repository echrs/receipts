import pytest

from .helpers import category_ids, gemini_reply, pending_scans, read_draft, save, scan


def test_scan_later_waits_without_asking_gemini(client, gemini, photo_files):
    pending_id = scan(client, later=True).json()["pending_id"]
    [entry] = pending_scans(client)
    assert (entry["id"], entry["status"], entry["attempts"], entry["store"]) == (pending_id, "queued", 0, None)
    assert photo_files() == {entry["photo"]}
    assert client.get(f"/api/pending/{pending_id}").status_code == 409
    assert gemini.requests == []


def test_a_read_scan_is_reviewed_later_without_asking_again(client, gemini):
    gemini.answers({"primary": [gemini_reply(26.23, [26.23])]})
    pending_id = scan(client, later=True).json()["pending_id"]
    assert client.post(f"/api/pending/{pending_id}/retry").json()["pending_id"] == pending_id
    [entry] = pending_scans(client)
    assert (entry["status"], entry["attempts"], entry["store"], entry["total"]) == ("ready", 1, "Lidl", 26.23)

    draft = client.get(f"/api/pending/{pending_id}").json()["draft"]
    assert (draft["total"], draft["photo"]) == (26.23, entry["photo"])
    assert len(gemini.requests) == 1


def test_failed_scan_is_kept_then_recovers(client, monkeypatch):
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "fail")
    failed = scan(client)
    assert failed.status_code == 503
    retry = f"/api/pending/{failed.json()['pending_id']}/retry"
    assert client.post(retry).status_code == 503
    [entry] = pending_scans(client)
    assert (entry["status"], entry["attempts"]) == ("failed", 2)
    assert "overloaded" in entry["last_error"]

    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "1")
    assert client.post(retry).status_code == 200
    [entry] = pending_scans(client)
    assert (entry["status"], entry["last_error"], entry["attempts"]) == ("ready", None, 3)


def test_failed_reread_keeps_the_earlier_reading(client, monkeypatch):
    pending_id = scan(client).json()["pending_id"]
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "fail")
    client.post(f"/api/pending/{pending_id}/retry")
    [entry] = pending_scans(client)
    assert (entry["status"], entry["store"], entry["total"]) == ("failed", "Konzum", 26.23)


def test_scan_stays_pending_until_saved(client):
    draft = read_draft(client)
    assert client.get("/api/pending/count").json()["count"] == 1
    save(client, draft)
    assert client.get("/api/pending/count").json()["count"] == 0


def test_duplicate_warning_survives_review_later(client):
    receipt = save(client, read_draft(client))
    pending_id = scan(client, later=True).json()["pending_id"]
    client.post(f"/api/pending/{pending_id}/retry")
    review = client.get(f"/api/pending/{pending_id}").json()
    assert review["duplicate_id"] == receipt["id"]
    assert client.post("/api/receipts", json=review["draft"]).status_code == 409
    assert client.get("/api/pending/count").json()["count"] == 1


def test_newest_scan_is_listed_first(client):
    first, second = (scan(client, later=True).json()["pending_id"] for _ in range(2))
    assert [e["id"] for e in pending_scans(client)] == [second, first]


def test_scan_whose_photo_is_gone_says_so(client, tmp_path):
    pending_id = scan(client, later=True).json()["pending_id"]
    (tmp_path / "photos" / pending_scans(client)[0]["photo"]).unlink()
    response = client.post(f"/api/pending/{pending_id}/retry")
    assert response.status_code == 422
    assert "photo for this scan is missing" in response.json()["detail"]


@pytest.mark.parametrize("answer", [gemini_reply(), 429], ids=["read", "failed"])
@pytest.mark.parametrize("retry", [False, True], ids=["first scan", "retry"])
def test_discard_while_being_read(client, gemini, photo_files, retry, answer):
    def discard_then_answer():
        for entry in pending_scans(client):
            assert client.delete(f"/api/pending/{entry['id']}").status_code == 200
        return answer

    gemini.answers(discard_then_answer)
    if retry:
        pending_id = scan(client, later=True).json()["pending_id"]
        response = client.post(f"/api/pending/{pending_id}/retry")
    else:
        response = scan(client)
    assert response.status_code == 404
    assert response.json()["detail"] == "That scan is no longer pending."
    assert pending_scans(client) == []
    assert photo_files() == set()


def test_unknown_scans_are_not_found(client):
    assert client.delete("/api/pending/999").status_code == 404
    assert client.post("/api/pending/999/retry").status_code == 404
    assert client.get("/api/pending/999").status_code == 404


def test_review_applies_rules_created_after_reading(client):
    drinks = category_ids(client)["Drinks"]
    pending_id = scan(client).json()["pending_id"]
    client.post("/api/rules", json={"pattern": "povratna", "category_id": drinks})
    items = client.get(f"/api/pending/{pending_id}").json()["draft"]["items"]
    deposit = next(i for i in items if i["raw_name"] == "POVRATNA NAKNADA")
    assert (deposit["category_id"], deposit["category_source"]) == (drinks, "rule")
