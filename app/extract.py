import json
import logging
import math
import os
import re
import time
from datetime import date

import httpx

DEFAULT_MODEL = "gemini-4-hydrogen"
DEFAULT_FALLBACK_MODELS = "gemini-3.5-flash-lite,gemma-4-31b-it"
GEMINI_4_TIMEOUT_SECONDS = 120
GEMINI_TIMEOUT_SECONDS = 60
DEFAULT_GEMMA_TIMEOUT_SECONDS = 90
SERVER_ERROR_RETRY_DELAY_SECONDS = 2.0
ATTEMPTS_PER_MODEL = 2
CHECK_MODEL_NAMES = "Check GEMINI_MODEL and GEMINI_FALLBACK_MODELS in the .env file, then restart."
# Must match SUM_TOLERANCE in static/checks.js.
SUM_TOLERANCE = 0.05
FAKE_MODEL = "fake"
HIGH_DETAIL_MODEL_PREFIX = "gemini-"

log = logging.getLogger(__name__)


class ExtractionError(Exception):
    status = 422


class RateLimited(ExtractionError):
    status = 429


class Overloaded(ExtractionError):
    status = 503


PROMPT = """You read photos of Croatian shop receipts (Konzum, Lidl, Plodine, Spar, Kaufland, Tommy, Studenac, Eurospin, dm, Müller and others).
Extract every purchased line into JSON.
A photo may be upside down or sideways; read it in the correct orientation.

Rules:
- Receipts print decimal commas; return plain numbers (1,29 -> 1.29).
- raw_name: the item text exactly as printed.
- clean_name: a short, readable product name that groups well across receipts. Keep brand and variant, drop pack size, codes and weights. Examples: "COCA COLA 0,5L PET" -> "Coca-Cola", "C.COLA ZERO 1,5L" -> "Coca-Cola Zero", "OZUJSKO PIVO 0,5 LIM" -> "Ožujsko pivo", "KRUH BIJELI 500G" -> "Kruh bijeli".
- quantity: units bought, or weight in kg for weighed goods. 1 if not printed.
- unit_price: price per unit or per kg; if not printed use line_total / quantity.
- line_total: the amount printed for that line. Only reduce it when the receipt prints a negative amount in the amount column for that item (e.g. "-0,50" right under it); fold that into the item and don't output it separately. Lines that only state a saving are informational, because the printed amount is already discounted: never subtract them and never output them. Example: Konzum's "POPUST 0,30" and "MULTIPLUSCARD POPUST 0,30" under an item, and savings summaries at the bottom.
- Discounts on the whole receipt (loyalty card, coupon, voucher) that print a negative amount are their own line with a negative line_total and category "Other", e.g. "Nagr.kupon 1234567 (10%) -5,00".
- Bottle deposit lines ("POVRATNA NAKNADA") are their own line, clean_name "Bottle deposit", category "Other".
- Never output subtotals, totals, VAT/PDV summaries, payment, card or change lines.
- Eurospin prints the quantity line ("3 KOM x 0,80 EUR/KOM") ABOVE the item name; the amount is on the name line.
- Kaufland prints the quantity line ("2 * 1,50", "0,500 kg * 12,00") BELOW the item name, and that line carries the item's amount.
- Metro: use the amount including VAT ("Iznos s PDV-om"). "BC GTIN … LOT … Zemlja podrijetla" lines are details of the item above, not items.
- category: exactly one of the allowed categories.
- store: the shop chain name, e.g. "Konzum".
- date: the purchase date, always output as YYYY-MM-DD. Receipts from any European country print it day-first: DD.MM.YYYY, DD/MM/YYYY, DD-MM-YYYY or with a two-digit year (DD.MM.YY, DD/MM/YY = 20YY), often next to a time. "05/03/26" is 5 March 2026, never May 3. Examples: Croatian "15.09.2026. 12:34:56" (trailing dot), Italian "30/11/2026 12:34" or "DATA 30-11-26", German "30.11.26 12:34". A four-digit year first means YYYY-MM-DD. Kaufland Croatia prints YY/MM/DD instead: "DATUM: 26/11/30" is 2026-11-30. Italian and many other receipts print the date at the very bottom, near the fiscal/document number. Ignore numbers that are not the date: receipt numbers ("Broj 12345-012-34-2026", "Račun br.", "DOC. N."), register or cashier numbers ("Blagajna 34-012"), JIR/ZKI codes, card numbers. Today is {today}; the purchase date is almost always today or a few days or weeks earlier, never in the future. Never guess a year you can't read; if no date is printed or it is unreadable, return an empty string.
- total: the grand total paid (UKUPNO / ZA PLATITI). currency: ISO code, usually EUR.
- If the image is not a receipt, return an empty items list and total 0.

Allowed categories: {categories}
"""

MULTI_IMAGE_NOTE = (
    "These {count} images are parts of ONE receipt, possibly in any order and overlapping. "
    "Work out their order from the header (store name) and the TOTAL line. "
    "A line that appears in two images is the same line: list it once. "
    "The item amounts should add up to the printed total. Return one receipt.\n"
)


def prompt_text(category_names: list[str], image_count: int = 1) -> str:
    text = PROMPT.format(categories=", ".join(category_names), today=date.today().isoformat())
    if image_count > 1:
        text = MULTI_IMAGE_NOTE.format(count=image_count) + text
    return text


def response_schema(category_names: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "store": {"type": "string"},
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "total": {"type": "number"},
            "currency": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "raw_name": {"type": "string"},
                        "clean_name": {"type": "string"},
                        "quantity": {"type": "number"},
                        "unit_price": {"type": "number"},
                        "line_total": {"type": "number"},
                        "category": {"type": "string", "enum": category_names},
                    },
                    "required": ["raw_name", "clean_name", "quantity", "line_total", "category"],
                },
            },
        },
        "required": ["store", "date", "total", "currency", "items"],
    }


def to_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[^\d,.\-]", "", str(value))
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


_DATE_RE = re.compile(
    r"(?<!\d)(?:(?P<iso_year>\d{4})[-./](?P<iso_month>\d{1,2})[-./](?P<iso_day>\d{1,2})"
    r"|(?P<day>\d{1,2})[-./](?P<month>\d{1,2})[-./](?P<year>\d{4}|\d{2}))(?!\d)"
)


def _date_or_none(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _past_year_first_date(match: re.Match[str], today: date) -> date | None:
    year, month, day = match["day"], match["month"], match["year"]
    if not len(year) == len(month) == len(day) == 2:
        return None
    found = _date_or_none(2000 + int(year), int(month), int(day))
    return found if found and found <= today else None


def _day_first_date(match: re.Match[str]) -> date | None:
    century = 2000 if len(match["year"]) == 2 else 0
    return _date_or_none(century + int(match["year"]), int(match["month"]), int(match["day"]))


def _day_or_year_first_date(match: re.Match[str], today: date, store: str) -> date | None:
    day_first = _day_first_date(match)
    year_first = _past_year_first_date(match, today)
    if year_first is None:
        return day_first
    if day_first is None or day_first > today:
        return year_first
    is_kaufland_format = "kaufland" in store.casefold() and "/" in match[0]
    return max(day_first, year_first) if is_kaufland_format else day_first


def to_date(value, store: str = "") -> str | None:
    today = date.today()
    for match in _DATE_RE.finditer(str(value or "")):
        if match["iso_year"]:
            found = _date_or_none(int(match["iso_year"]), int(match["iso_month"]), int(match["iso_day"]))
        else:
            found = _day_or_year_first_date(match, today, store)
        if found and 2000 <= found.year <= today.year + 1:
            return found.isoformat()
    return None


def parse(text: str, categories: list[dict]) -> dict:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as e:
        raise ExtractionError("The receipt reader returned something unreadable. Try again.") from e
    if not isinstance(data, dict):
        raise ExtractionError("The receipt reader returned an unexpected format. Try again.")

    by_name = {c["name"].casefold(): c["id"] for c in categories}
    fallback = by_name["other"]

    items = []
    for raw in data.get("items") or []:
        if not isinstance(raw, dict):
            continue
        raw_name = str(raw.get("raw_name") or "").strip()
        line_total = to_number(raw.get("line_total"))
        if not raw_name or line_total is None:
            continue
        quantity = to_number(raw.get("quantity")) or 1.0
        unit_price = to_number(raw.get("unit_price"))
        if unit_price is None:
            unit_price = line_total / quantity
        items.append({
            "raw_name": raw_name,
            "clean_name": str(raw.get("clean_name") or "").strip() or raw_name,
            "quantity": round(quantity, 3),
            "unit_price": round(unit_price, 2),
            "line_total": round(line_total, 2),
            "category_id": by_name.get(str(raw.get("category") or "").casefold(), fallback),
            "category_source": "ai",
        })

    total = to_number(data.get("total"))
    total_was_printed = bool(total)
    if not total:
        total = sum(i["line_total"] for i in items)

    store = str(data.get("store") or "").strip()
    return {
        "store": store,
        "date": to_date(data.get("date"), store),
        "total": round(total, 2),
        "currency": (str(data.get("currency") or "EUR").strip().upper() or "EUR")[:3],
        "items": items,
        "total_was_printed": total_was_printed,
    }


FAKE_RESPONSE = {
    "store": "Konzum",
    "date": None,
    "total": 26.23,
    "currency": "EUR",
    "items": [
        {"raw_name": "COCA COLA 0,5L PET", "clean_name": "Coca-Cola", "quantity": 2, "unit_price": 1.39, "line_total": 2.78, "category": "Drinks"},
        {"raw_name": "OZUJSKO PIVO 0,5L LIM", "clean_name": "Ožujsko pivo", "quantity": 4, "unit_price": 1.19, "line_total": 4.76, "category": "Alcohol"},
        {"raw_name": "KRUH BIJELI 500G", "clean_name": "Kruh bijeli", "quantity": 1, "unit_price": 1.49, "line_total": 1.49, "category": "Bread & bakery"},
        {"raw_name": "MLIJEKO DUKAT 2,8% 1L", "clean_name": "Mlijeko Dukat", "quantity": 2, "unit_price": 1.25, "line_total": 2.50, "category": "Dairy"},
        {"raw_name": "BANANE KG", "clean_name": "Banane", "quantity": 1.234, "unit_price": 1.49, "line_total": 1.84, "category": "Fruit & veg"},
        {"raw_name": "MILKA ALPINE MILK 100G", "clean_name": "Milka čokolada", "quantity": 1, "unit_price": 1.59, "line_total": 1.59, "category": "Sweets & snacks"},
        {"raw_name": "PERSIL GEL 1,5L", "clean_name": "Persil gel", "quantity": 1, "unit_price": 8.99, "line_total": 8.99, "category": "Household & cleaning"},
        {"raw_name": "C.COLA ZERO 1,5L", "clean_name": "Coca-Cola Zero", "quantity": 1, "unit_price": 2.29, "line_total": 2.29, "category": "Drinks"},
        {"raw_name": "POVRATNA NAKNADA", "clean_name": "Bottle deposit", "quantity": 7, "unit_price": 0.07, "line_total": 0.49, "category": "Other"},
        {"raw_name": "POPUST MULTIPLUS KARTICA", "clean_name": "Loyalty discount", "quantity": 1, "unit_price": -0.50, "line_total": -0.50, "category": "Other"},
    ],
}


def fake_mode() -> bool:
    return os.environ.get("RECEIPTS_FAKE_EXTRACT") in ("1", "fail")


def fake_failure() -> bool:
    return os.environ.get("RECEIPTS_FAKE_EXTRACT") == "fail"


def _fake_response_text() -> str:
    return json.dumps(dict(FAKE_RESPONSE, date=date.today().isoformat()))


def models_to_try() -> list[str]:
    primary = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    fallbacks = os.environ.get("GEMINI_FALLBACK_MODELS", DEFAULT_FALLBACK_MODELS)
    models = [primary] + [m.strip() for m in fallbacks.split(",") if m.strip()]
    return list(dict.fromkeys(models))


def timeout_seconds(model: str) -> float:
    if model.startswith("gemma-"):
        return float(os.environ.get("GEMMA_TIMEOUT_SECONDS") or DEFAULT_GEMMA_TIMEOUT_SECONDS)
    if model.startswith("gemini-4-"):
        return GEMINI_4_TIMEOUT_SECONDS
    return GEMINI_TIMEOUT_SECONDS


def _make_client(api_key: str):
    from google import genai

    return genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})


def _generate(client, model: str, jpegs: list[bytes], category_names: list[str]) -> str:
    from google.genai import types

    images = [types.Part.from_bytes(data=jpeg, mime_type="image/jpeg") for jpeg in jpegs]
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_json_schema=response_schema(category_names),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        http_options=types.HttpOptions(
            timeout=int(timeout_seconds(model) * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    if model.startswith(HIGH_DETAIL_MODEL_PREFIX):
        for image in images:
            image.media_resolution = types.PartMediaResolution(
                level=types.PartMediaResolutionLevel.MEDIA_RESOLUTION_ULTRA_HIGH
            )
        config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.HIGH)
    response = client.models.generate_content(
        model=model,
        contents=[*images, prompt_text(category_names, len(images))],
        config=config,
    )
    return response.text


def _is_timeout(error: Exception) -> bool:
    return isinstance(error, (TimeoutError, httpx.TimeoutException))


def _exhausted_error(reasons: set[str]) -> ExtractionError:
    if reasons == {"rate_limited"}:
        return RateLimited("Gemini's free-tier limit was hit on every model. Try again in a minute.")
    if reasons == {"overloaded"}:
        return Overloaded("Gemini is overloaded right now. Try again in a minute.")
    if reasons == {"timeout"}:
        return Overloaded("Gemini didn't answer in time on any model. Try again in a minute.")
    if reasons == {"server_error"}:
        return Overloaded("Gemini had a server error on every model. Try again in a minute.")
    if reasons == {"missing"}:
        return ExtractionError(f"Gemini doesn't have any of the models in your settings. {CHECK_MODEL_NAMES}")
    described = {"overloaded": "overloaded", "rate_limited": "at its free-tier limit", "timeout": "too slow",
                 "server_error": "failing with a server error", "missing": "not found"}
    parts = " or ".join(text for reason, text in described.items() if reason in reasons)
    hint = f" {CHECK_MODEL_NAMES}" if "missing" in reasons else ""
    return Overloaded(f"Every Gemini model was {parts}. Try again in a minute.{hint}")


def _round_like_javascript(n: float) -> int:
    return math.floor(n + 0.5)


def sum_gap(items: list[dict], total) -> float:
    def cents(n) -> int:
        return _round_like_javascript((to_number(n) or 0) * 100)

    return (cents(total) - sum(cents(i.get("line_total")) for i in items)) / 100


def sum_ok(items: list[dict], total) -> bool:
    return abs(sum_gap(items, total)) <= SUM_TOLERANCE


def _without_key(error_text: str, api_key: str) -> str:
    return error_text.replace(api_key, "[key]")


def _ask_models_in_order(
    jpegs: list[bytes], category_names: list[str], models: list[str]
) -> tuple[str, str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ExtractionError("GEMINI_API_KEY is not set. Add it to the .env file and restart.")

    from google.genai import errors

    client = _make_client(api_key)
    reasons: set[str] = set()
    for model in models:
        for attempt in range(ATTEMPTS_PER_MODEL):
            try:
                return _generate(client, model, jpegs, category_names), model
            except errors.APIError as e:
                if e.code in (500, 502, 503):
                    reasons.add("overloaded" if e.code == 503 else "server_error")
                    if attempt < ATTEMPTS_PER_MODEL - 1:
                        time.sleep(SERVER_ERROR_RETRY_DELAY_SECONDS)
                        continue
                    break
                if e.code == 429:
                    reasons.add("rate_limited")
                    break
                if e.code == 504:
                    reasons.add("timeout")
                    break
                if e.code == 404:
                    reasons.add("missing")
                    break
                message = _without_key(e.message or "", api_key)
                if e.code in (401, 403) or "API key" in message:
                    raise ExtractionError(
                        f"Gemini refused access ({e.code}): {message} "
                        "Check GEMINI_API_KEY in the .env file, then restart."
                    ) from e
                raise ExtractionError(f"Gemini error ({e.code}): {message}") from e
            except Exception as e:
                if _is_timeout(e):
                    reasons.add("timeout")
                    break
                raise ExtractionError(f"Couldn't reach Gemini: {_without_key(str(e), api_key)}") from e
    raise _exhausted_error(reasons)


def _read(jpegs: list[bytes], categories: list[dict], models: list[str]) -> dict:
    text, model = _ask_models_in_order(jpegs, [c["name"] for c in categories], models)
    return dict(parse(text, categories), model=model)


def _needs_second_reading(draft: dict) -> bool:
    return bool(draft["items"] and draft["total"]) and not sum_ok(draft["items"], draft["total"])


def _closer_to_printed_total(first: dict, second: dict) -> dict:
    second_can_be_compared = second["items"] and second["total_was_printed"]
    if not second_can_be_compared:
        return first
    return second if _abs_gap(second) < _abs_gap(first) else first


def _abs_gap(draft: dict) -> float:
    return abs(sum_gap(draft["items"], draft["total"]))


def _read_twice_if_sum_is_off(jpegs: list[bytes], categories: list[dict]) -> dict:
    models = models_to_try()
    first = _read(jpegs, categories, models)
    later_models = models[models.index(first["model"]) + 1:]
    if not _needs_second_reading(first) or not later_models:
        return first
    try:
        second = _read(jpegs, categories, later_models)
    except ExtractionError as e:
        log.info("Sum mismatch from %s (gap %.2f); retry failed, keeping it: %s",
                 first["model"], sum_gap(first["items"], first["total"]), e)
        return first
    kept = _closer_to_printed_total(first, second)
    log.info("Sum mismatch from %s (gap %.2f); retried with %s (gap %.2f); kept %s",
             first["model"], _abs_gap(first), second["model"], _abs_gap(second), kept["model"])
    return kept


def extract(jpegs: list[bytes], categories: list[dict]) -> dict:
    if fake_failure():
        raise Overloaded("Gemini is overloaded right now. Try again in a minute. (fake failure)")
    if fake_mode():
        draft = dict(parse(_fake_response_text(), categories), model=FAKE_MODEL)
    else:
        draft = _read_twice_if_sum_is_off(jpegs, categories)
    del draft["total_was_printed"]
    return draft
