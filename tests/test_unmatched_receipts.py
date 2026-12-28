import pytest

from .helpers import category_ids, run_checks_js, save


@pytest.fixture
def unmatched(client):
    def add(store, date, total, lines):
        items = [{"raw_name": "KRUH", "line_total": lines, "category_id": category_ids(client)["Pantry"]}]
        save(client, {"store": store, "date": date, "total": total, "items": items})

    add("Matching", "2026-09-10", 10, 10)
    add("5 cents off", "2026-09-10", 10.05, 10)
    add("Over", "2026-09-01", 10, 20.1)
    add("Under", "2026-09-30", 20.2, 10)
    add("6 cents off in August", "2026-08-31", 10.06, 10)

    def found(query):
        overview = client.get(f"/api/overview?{query}").json()
        [result] = run_checks_js("unmatchedReceipts", [client.get("/api/receipts").json(), overview])
        return {r["store"] for r in result["receipts"]}, result["offBy"]

    return found


@pytest.mark.parametrize("query, expected", [
    ("period=custom&start=2026-09-01&end=2026-09-30", ({"Over", "Under"}, 20.3)),
    ("period=custom&start=2026-08-01&end=2026-08-31", ({"6 cents off in August"}, 0.06)),
    ("period=custom&start=2026-09-02&end=2026-09-29", (set(), 0)),
    ("period=all", ({"Over", "Under", "6 cents off in August"}, 20.36)),
])
def test_receipts_that_do_not_add_up_are_found_within_the_period(unmatched, query, expected):
    assert unmatched(query) == expected
