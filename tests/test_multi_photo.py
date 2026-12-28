import pytest

from .helpers import PHOTO, gemini_reply, get_receipt, pending_scans, read_draft, save, scan


def without_photo_list(draft):
    return {k: v for k, v in draft.items() if k != "photos"}


def test_two_photos_make_one_receipt(client, photo_files):
    draft = read_draft(client, PHOTO, PHOTO)
    assert len(draft["photos"]) == 2 and draft["photo"] == draft["photos"][0]
    assert photo_files() == set(draft["photos"])

    receipt = save(client, draft)
    assert receipt["photos"] == draft["photos"]
    assert pending_scans(client) == []
    assert len(client.get("/api/receipts").json()) == 1

    assert client.delete(f"/api/receipts/{receipt['id']}").status_code == 200
    assert photo_files() == set()


def test_gemini_gets_every_photo_in_order_then_the_instructions(client, gemini, photo_files, tmp_path):
    gemini.answers(gemini_reply())
    names = read_draft(client, PHOTO, PHOTO)["photos"]
    [request] = gemini.requests
    assert request.photos == [(tmp_path / "photos" / name).read_bytes() for name in names]
    assert "These 2 images are parts of ONE receipt, possibly in any order" in request.prompt
    assert "upside down" in request.prompt
    assert "top to bottom" not in request.prompt

    gemini.answers(gemini_reply())
    read_draft(client)
    assert len(gemini.requests[0].photos) == 1
    assert "ONE receipt" not in gemini.requests[0].prompt


def test_scan_later_then_retry_reads_all_photos(client, gemini):
    gemini.answers(gemini_reply())
    queued = scan(client, PHOTO, PHOTO, PHOTO, later=True).json()
    assert queued["status"] == "queued"
    assert gemini.requests == []
    [entry] = pending_scans(client)
    assert (entry["id"], len(entry["photos"])) == (queued["pending_id"], 3)

    retry = client.post(f"/api/pending/{entry['id']}/retry")
    assert retry.json()["draft"]["photos"] == entry["photos"]
    assert len(gemini.requests[0].photos) == 3


def test_failed_scan_returns_all_photos(client, monkeypatch):
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "fail")
    response = scan(client, PHOTO, PHOTO)
    assert response.status_code == 503
    assert len(response.json()["photos"]) == 2


def test_discard_deletes_every_photo(client, photo_files):
    pending_id = scan(client, PHOTO, PHOTO, later=True).json()["pending_id"]
    assert len(photo_files()) == 2
    assert client.delete(f"/api/pending/{pending_id}").status_code == 200
    assert photo_files() == set()


def test_saving_uses_the_scans_own_photos_not_the_list_sent_back(client):
    other = save(client, read_draft(client, PHOTO, PHOTO))
    draft = read_draft(client, PHOTO, PHOTO)
    receipt = save(client, draft, photos=[draft["photo"], *other["photos"]], store="Other")
    assert receipt["photos"] == draft["photos"]
    assert get_receipt(client, other["id"])["photos"] == other["photos"]


def test_saving_with_only_the_first_photo_keeps_them_all(client):
    for photos in ([PHOTO], [PHOTO] * 3):
        draft = read_draft(client, *photos)
        assert len(draft["photos"]) == len(photos)
        assert save(client, without_photo_list(draft), force=True)["photos"] == draft["photos"]
    assert pending_scans(client) == []


def test_saving_with_a_later_photo_of_a_waiting_scan_uses_the_whole_scan(client, photo_files):
    draft = read_draft(client, PHOTO, PHOTO)
    receipt = save(client, draft, photo=draft["photos"][1])
    assert receipt["photos"] == draft["photos"]
    client.delete(f"/api/receipts/{receipt['id']}")
    assert pending_scans(client) == []
    assert photo_files() == set()


@pytest.mark.parametrize("which", [0, 1])
def test_a_saved_receipts_photo_cannot_be_saved_again(client, photo_files, which):
    first = save(client, read_draft(client, PHOTO, PHOTO))
    second = {**first, "store": "Other", "photo": first["photos"][which], "force": True}
    response = client.post("/api/receipts", json=second)
    if response.status_code == 200:
        client.delete(f"/api/receipts/{response.json()['id']}")
    assert photo_files() == set(first["photos"])
    assert response.status_code == 409
    assert "already belongs to a saved receipt" in response.json()["detail"]
    assert response.json()["receipt_id"] == first["id"]
    assert [r["id"] for r in client.get("/api/receipts").json()] == [first["id"]]

    edited = client.put(f"/api/receipts/{first['id']}", json={**first, "store": "Edited"})
    assert (edited.status_code, edited.json()["store"], edited.json()["photos"]) == (200, "Edited", first["photos"])


def test_ten_photos_is_the_limit(client, photo_files):
    response = scan(client, *[PHOTO] * 11)
    assert response.status_code == 400
    assert "up to 10 photos" in response.json()["detail"]
    assert photo_files() == set()
    assert pending_scans(client) == []
    assert scan(client, *[PHOTO] * 10, later=True).status_code == 200
