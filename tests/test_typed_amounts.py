import pytest

from .helpers import run_checks_js

READABLE = {
    "1.234,56": 1234.56,
    "1,234.56": 1234.56,
    "1234,56": 1234.56,
    "1234.56": 1234.56,
    "1 234,56": 1234.56,
    "1.234.567,89": 1234567.89,
    "1.234": 1234,
    "12,5": 12.5,
    "12.50": 12.5,
    "12,": 12,
    ",5": 0.5,
    "0": 0,
    "-0,50": -0.5,
    "-1.234,56": -1234.56,
    "\u22121.234,56\u00a0€": -1234.56,
    " 12,50 € ": 12.5,
    "€ 12,50": 12.5,
}
UNREADABLE = [
    "", " ", "-", "€", "abc", "12,50abc", "1,234", "0.500", "1.2345", "1.234.56", "1,2,3", "12 50", "5,00-", "1e3",
]
MISSING_NAME = "This line has a price but no name. Add a name or remove the line."
MISSING_AMOUNT = "Enter an amount. Use 0 if it cost nothing."


def typed_line(amount, raw_name="", clean_name=""):
    [typed] = run_checks_js("typedAmount", ["line_total", amount])
    return {"raw_name": raw_name, "clean_name": clean_name, **typed}


def errors(line):
    [found] = run_checks_js("lineErrors", [line])
    return found["name"], found["amount"]


def test_amounts_are_read_the_croatian_and_the_english_way():
    amounts = run_checks_js("parseAmount", *[[text] for text in READABLE])
    assert dict(zip(READABLE, amounts, strict=True)) == READABLE


def test_unclear_amounts_are_not_guessed():
    amounts = run_checks_js("parseAmount", *[[text] for text in UNREADABLE])
    assert dict(zip(UNREADABLE, amounts, strict=True)) == dict.fromkeys(UNREADABLE)


def test_amounts_filled_in_by_the_form_read_back_unchanged():
    amounts = [0, 0.05, 0.5, 12.5, 999.99, 1234, 1234.56, 1234567.89, -0.5, -1234.56]
    texts = run_checks_js("inputMoney", *[[amount] for amount in amounts])
    assert run_checks_js("parseAmount", *[[text] for text in texts]) == amounts


def test_unreadable_price_is_named_in_the_error():
    assert errors(typed_line("12,5o", clean_name="Kruh")) == (
        None, 'Can\'t read "12,5o" as an amount. Write it like 12,50 or 1.234,56.')


@pytest.mark.parametrize("amount, name, expected", [
    ("2,00", "", (MISSING_NAME, None)),
    ("-2,00", "  ", (MISSING_NAME, None)),
    ("2,00", "Kruh", (None, None)),
    ("0,00", "Kruh", (None, None)),
    ("", "Kruh", (None, MISSING_AMOUNT)),
    ("0,00", "", (None, None)),
    ("", "", (None, None)),
])
def test_only_completely_empty_lines_may_miss_a_name_or_an_amount(amount, name, expected):
    assert errors(typed_line(amount, clean_name=name)) == expected


def test_scanned_line_keeps_its_printed_name_when_the_name_is_cleared():
    assert errors(typed_line("2,00", raw_name="KRUH")) == (None, None)
