import pytest

from .helpers import gemini_reply, read_draft, run_checks_js

CASES = {
    "exact": ([1.29, 2.50, -0.50], 3.29, True),
    "float noise": ([0.1, 0.2], 0.3, True),
    "rounding within 5 cents": ([2.00, 1.00], 3.05, True),
    "6 cents off": ([2.00, 1.00], 3.06, False),
    "subtracted POPUST": ([4.00, -12.00], 80.00, False),
    "missing line": ([1.0], 2.0, False),
    "text amounts": (["1.5", None], 1.5, True),
}


@pytest.fixture(scope="module")
def results():
    calls = [([{"line_total": amount} for amount in amounts], total) for amounts, total, _ in CASES.values()]
    return dict(zip(CASES, run_checks_js("sumCheck", *calls), strict=True))


@pytest.mark.parametrize("name", CASES)
def test_sum_check_allows_up_to_5_cents(results, name):
    assert results[name]["ok"] is CASES[name][2]


def test_sum_check_reports_difference(results):
    assert results["missing line"]["sum"] == 1.0
    assert results["missing line"]["diff"] == 1.0


@pytest.mark.parametrize("name", CASES)
def test_server_asks_for_a_second_reading_exactly_when_the_page_would_warn(client, gemini, name):
    amounts, total, ok = CASES[name]
    gemini.answers(gemini_reply(total, amounts))
    read_draft(client)
    assert gemini.models_asked == (["primary"] if ok else ["primary", "backup-1"])
