from datetime import date, timedelta

import pytest

from .helpers import add_receipt, category_ids, save

DAY = timedelta(days=1)


@pytest.fixture
def shop(client, clock):
    clock.set(date(2026, 9, 25))
    add_receipt(client, "2026-08-10", "Konzum", [
        ("Coca-Cola", 2.78, "Drinks", 2), ("Kruh bijeli", 1.49, "Bread & bakery")])
    add_receipt(client, "2026-09-02", "Lidl", [
        ("Coca-Cola", 1.39, "Drinks"), ("Ožujsko pivo", 4.76, "Alcohol", 4), ("Loyalty discount", -0.5, "Other")])
    add_receipt(client, "2026-09-20", "Konzum", [
        ("coca-cola", 2.29, "Drinks"), ("Persil gel", 8.99, "Household & cleaning")])
    return client


@pytest.mark.parametrize("today, query, current, previous", [
    ("2026-09-25", "period=this_month", ("2026-09-01", "2026-09-25"), ("2026-08-01", "2026-08-25")),
    ("2026-09-25", "", ("2026-09-01", "2026-09-25"), ("2026-08-01", "2026-08-25")),
    ("2026-03-31", "period=this_month", ("2026-03-01", "2026-03-31"), ("2026-02-01", "2026-02-28")),
    ("2026-05-31", "period=this_month", ("2026-05-01", "2026-05-31"), ("2026-04-01", "2026-04-30")),
    ("2026-01-15", "period=this_month", ("2026-01-01", "2026-01-15"), ("2025-12-01", "2025-12-15")),
    ("2026-09-25", "period=prev_month", ("2026-08-01", "2026-08-31"), ("2026-07-01", "2026-07-31")),
    ("2026-09-25", "period=this_year", ("2026-01-01", "2026-09-25"), ("2025-01-01", "2025-09-25")),
    ("2026-09-25", "period=custom&start=2026-09-10&end=2026-09-01",
     ("2026-09-01", "2026-09-10"), ("2026-08-22", "2026-08-31")),
])
def test_periods_count_exactly_their_own_days(client, clock, today, query, current, previous):
    clock.set(date.fromisoformat(today))
    edge_days = {date.fromisoformat(first) - DAY * before for first, _ in (current, previous) for before in (0, 1)}
    edge_days |= {date.fromisoformat(last) + DAY * after for _, last in (current, previous) for after in (0, 1)}
    doubling_amounts = {day.isoformat(): 2**n for n, day in enumerate(sorted(edge_days))}
    for day, amount in doubling_amounts.items():
        add_receipt(client, day, "Lidl", [("Kruh", amount, "Pantry")])

    overview = client.get(f"/api/overview?{query}").json()
    assert (overview["start"], overview["end"]) == current
    assert overview["total"] == sum(a for day, a in doubling_amounts.items() if current[0] <= day <= current[1])
    assert overview["prev_total"] == sum(a for day, a in doubling_amounts.items() if previous[0] <= day <= previous[1])


@pytest.mark.parametrize("query", [
    "period=custom", "period=custom&start=2026-09-01", "period=custom&start=x&end=y", "period=fortnight"])
def test_bad_period_is_refused(client, query):
    assert client.get(f"/api/overview?{query}").status_code == 400


def test_overview_this_month(shop):
    data = shop.get("/api/overview").json()
    assert (data["total"], data["receipts"], data["prev_total"], data["change_pct"]) == (16.93, 2, 4.27, 296.5)
    assert [(c["name"], c["total"], c["pct"]) for c in data["categories"]] == [
        ("Household & cleaning", 8.99, 53.1), ("Alcohol", 4.76, 28.1), ("Drinks", 3.68, 21.7), ("Other", -0.5, -3.0),
    ]
    assert [(p["name"].casefold(), p["total"], p["times"]) for p in data["top_products"]] == [
        ("persil gel", 8.99, 1), ("ožujsko pivo", 4.76, 1), ("coca-cola", 3.68, 2),
    ]


def test_categories_that_add_up_to_zero_are_left_out(client):
    add_receipt(client, "2026-09-02", "Lidl", [
        ("Deposit", 0.5, "Other"), ("Deposit back", -0.5, "Other"), ("Kruh", 2, "Pantry")])
    data = client.get("/api/overview?period=all").json()
    assert [(c["name"], c["total"]) for c in data["categories"]] == [("Pantry", 2)]


def test_categories_count_items_of_a_receipt_with_total_zero(client):
    kruh = {"raw_name": "KRUH", "line_total": 5, "category_id": category_ids(client)["Pantry"]}
    save(client, {"store": "Lidl", "date": "2026-09-02", "total": 0, "items": [kruh]})
    data = client.get("/api/overview?period=all").json()
    assert data["total"] == 5
    assert [(c["name"], c["total"], c["pct"]) for c in data["categories"]] == [("Pantry", 5, 100)]


def test_overview_all_time_has_no_comparison(shop):
    data = shop.get("/api/overview?period=all").json()
    assert (data["total"], data["receipts"], data["prev_total"], data["change_pct"]) == (21.2, 3, None, None)


def test_category_detail_with_monthly_trend(shop):
    url = f"/api/categories/{category_ids(shop)['Drinks']}/detail"
    detail = shop.get(f"{url}?period=all").json()
    assert (detail["name"], detail["total"], detail["share_pct"]) == ("Drinks", 6.46, 30.5)
    [cola] = detail["products"]
    assert (cola["times"], cola["quantity"]) == (3, 4)
    assert detail["monthly"] == [{"month": "2026-08", "total": 2.78}, {"month": "2026-09", "total": 3.68}]

    this_year = shop.get(f"{url}?period=this_year").json()["monthly"]
    assert [m["month"] for m in this_year] == [f"2026-0{n}" for n in range(1, 10)]
    assert [m["total"] for m in this_year] == [0, 0, 0, 0, 0, 0, 0, 2.78, 3.68]
    assert shop.get("/api/categories/9999/detail").status_code == 404


def test_search_ignores_case_and_adds_up_matches(shop):
    result = shop.get("/api/search?q=COLA&period=all").json()
    assert (result["total"], result["lines"], result["quantity"]) == (6.46, 3, 4)
    assert [m["total"] for m in result["monthly"]] == [2.78, 3.68]
    assert [i["date"] for i in result["items"]] == ["2026-09-20", "2026-09-02", "2026-08-10"]


@pytest.mark.parametrize("query, lines", [("ožujsko", 1), ("OŽUJSKO", 1), ("%", 0), ("_", 0), ("  ", 0)])
def test_search_croatian_letters_and_symbols(shop, query, lines):
    assert shop.get("/api/search", params={"q": query, "period": "all"}).json()["lines"] == lines
