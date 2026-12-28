import json
from datetime import date

import pytest

from .helpers import category_ids, gemini_reply, pending_scans, read_draft, scan


def test_croatian_numbers_and_unknown_categories(client, gemini):
    gemini.answers(json.dumps({
        "store": " Lidl ", "date": "03.09.2026.", "total": "1.234,56", "currency": "eur",
        "items": [
            {"raw_name": "PIVO", "clean_name": "", "quantity": "2", "line_total": "2,38", "category": "Beverages"},
            {"raw_name": "KRUH", "clean_name": "Kruh", "line_total": 1.5, "category": "bread & bakery"},
            {"raw_name": "", "line_total": 1},
            {"raw_name": "NO PRICE"},
            "garbage",
        ],
    }))
    draft = read_draft(client)
    assert (draft["store"], draft["date"], draft["total"], draft["currency"]) == ("Lidl", "2026-09-03", 1234.56, "EUR")
    beer, bread = draft["items"]
    ids = category_ids(client)
    assert (beer["clean_name"], beer["quantity"], beer["unit_price"], beer["line_total"]) == ("PIVO", 2, 1.19, 2.38)
    assert (beer["category_id"], beer["category_source"]) == (ids["Other"], "ai")
    assert (bread["quantity"], bread["category_id"]) == (1, ids["Bread & bakery"])


def test_missing_total_becomes_the_sum_of_the_lines(client, gemini):
    gemini.answers(json.dumps({"items": [{"raw_name": "A", "line_total": 1.1}, {"raw_name": "B", "line_total": 2.2}]}))
    draft = read_draft(client)
    assert (draft["total"], draft["date"], draft["currency"]) == (3.3, None, "EUR")


@pytest.mark.parametrize("text", ["not json", "[1, 2]", ""])
def test_unreadable_answer_is_kept_as_a_failed_scan(client, gemini, text):
    gemini.answers(text)
    response = scan(client)
    assert response.status_code == 422
    assert "Try again" in response.json()["detail"]
    assert [e["status"] for e in pending_scans(client)] == ["failed"]


@pytest.mark.parametrize("printed, expected", [
    ("2026-09-20", "2026-09-20"),
    ("15.09.2026.", "2026-09-15"),
    ("15.09.2026. 12:34:56", "2026-09-15"),
    ("30/11/2026 12:34", "2026-11-30"),
    ("30-11-2026", "2026-11-30"),
    ("30.11.26", "2026-11-30"),
    ("30-11-26 12:34", "2026-11-30"),
    pytest.param("05/03/26", "2026-03-05", id="5 March, not May 3"),
    ("5.3.2026", "2026-03-05"),
    ("2026/11/30", "2026-11-30"),
    ("31/02/2026", None),
    ("13/13/26", None),
    ("", None),
    (None, None),
    ("no date", None),
    pytest.param("26/11/30", "2026-11-30", id="Kaufland year first, day first is in the future"),
    ("DATUM: 26/11/30", "2026-11-30"),
    pytest.param("Račun 12-3-4567 30.11.2026", "2026-11-30", id="receipt number before the date"),
    ("30.11.2026 DOC 1234-12-05", "2026-11-30"),
    ("30.11.1999", None),
    pytest.param("01.02.99", None, id="2099 is implausible and 2001-02-99 is no date"),
])
def test_european_dates(client, gemini, clock, printed, expected):
    clock.set(date(2026, 12, 11))
    gemini.answers(gemini_reply(date=printed))
    assert read_draft(client)["date"] == expected


@pytest.mark.parametrize("store, printed, scanned_on, expected", [
    pytest.param("Kaufland", "26/11/01", "2026-11-01", "2026-11-01", id="Kaufland, first of the month"),
    pytest.param("Kaufland", "26/11/05", "2026-11-05", "2026-11-05", id="Kaufland, early in the month"),
    pytest.param("KAUFLAND HRVATSKA", "DATUM: 26/11/15", "2026-11-20", "2026-11-15", id="Kaufland, mid-month"),
    pytest.param("Kaufland", "26/11/30", "2026-11-30", "2026-11-30", id="Kaufland, late in the month"),
    pytest.param("Kaufland", "26/12/31", "2027-01-02", "2026-12-31", id="Kaufland, last year's last day"),
    pytest.param("Kaufland", "27/01/02", "2027-01-02", "2027-01-02", id="Kaufland, just after New Year"),
    pytest.param("Kaufland", "26/11/25", "2026-12-11", "2026-11-25", id="Kaufland, also valid as last year"),
    pytest.param("Kaufland", "05/11/26", "2026-11-05", "2026-11-05", id="Kaufland, turned day first by Gemini"),
    pytest.param("Kaufland", "05.11.26", "2026-11-05", "2026-11-05", id="Kaufland with dots"),
    pytest.param("Lidl", "26/11/25", "2026-12-11", "2025-11-26", id="last year's receipt from another shop"),
    pytest.param("Lidl", "05/11/26", "2026-11-05", "2026-11-05", id="another shop, early in the month"),
    pytest.param("Lidl", "31/12/26", "2027-01-02", "2026-12-31", id="another shop, last year's last day"),
    pytest.param("Lidl", "26/11/30", "2026-11-30", "2026-11-30", id="Kaufland date with the shop misread"),
])
def test_two_digit_years_are_read_the_way_the_shop_prints_them(
        client, gemini, clock, store, printed, scanned_on, expected):
    clock.set(date.fromisoformat(scanned_on))
    gemini.answers(gemini_reply(store=store, date=printed))
    assert read_draft(client)["date"] == expected


def test_gemini_is_told_what_it_needs_to_know(client, gemini, clock):
    clock.set(date(2026, 12, 11))
    gemini.answers(gemini_reply())
    read_draft(client)
    [request] = gemini.requests
    store_layouts = ("MULTIPLUSCARD POPUST", "Nagr.kupon", "EUR/KOM", "0,500 kg * 12,00", "26/11/30",
                     "Iznos s PDV-om", "BC GTIN")
    dates = ("Today is 2026-12-11", "DD.MM.YYYY", "15.09.2026.", "DD/MM/YYYY", "Blagajna")
    for phrase in (*store_layouts, *dates, "upside down"):
        assert phrase in request.prompt
    allowed = request.settings["responseJsonSchema"]["properties"]["items"]["items"]["properties"]["category"]["enum"]
    assert allowed == list(category_ids(client))


@pytest.mark.parametrize("key", [None, "  "])
def test_missing_key_is_a_friendly_error(client, gemini, monkeypatch, key):
    monkeypatch.delenv("GEMINI_API_KEY")
    if key:
        monkeypatch.setenv("GEMINI_API_KEY", key)
    response = scan(client)
    assert response.status_code == 422
    assert "GEMINI_API_KEY is not set" in response.json()["detail"]
    assert gemini.requests == []
