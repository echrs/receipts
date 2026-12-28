import httpx
import pytest

from .helpers import PHOTO, gemini_reply, pending_scans, read_draft, scan

READ = gemini_reply()
SLOW = httpx.ReadTimeout("slow")
MODELS = ("primary", "backup-1", "backup-2")


@pytest.mark.parametrize("answers, asked, waits", [
    *[({"primary": [code, READ]}, ["primary", "primary"], [2]) for code in (500, 502, 503)],
    *[({"primary": [code, code], "backup-1": [READ]}, ["primary", "primary", "backup-1"], [2])
      for code in (500, 502, 503)],
    *[({"primary": [error], "backup-1": [READ]}, ["primary", "backup-1"], []) for error in (404, 429, 504, SLOW)],
])
def test_busy_model_is_retried_and_then_the_next_one_reads(client, gemini, clock, answers, asked, waits):
    gemini.answers(answers)
    draft = read_draft(client)
    assert (draft["store"], draft["model"]) == ("Lidl", asked[-1])
    assert gemini.models_asked == asked
    assert clock.waits == waits


@pytest.mark.parametrize("error, message", [
    (400, "error 400"),
    (401, "Check GEMINI_API_KEY"),
    (403, "Check GEMINI_API_KEY"),
    ((400, "API key not valid. Please pass a valid API key."), "Check GEMINI_API_KEY"),
    (httpx.ConnectError("no network"), "Couldn't reach Gemini"),
])
def test_errors_every_model_would_give_stop_at_once(client, gemini, clock, error, message):
    gemini.answers({"primary": [error]})
    response = scan(client)
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert gemini.models_asked == ["primary"]
    assert clock.waits == []


@pytest.mark.parametrize("errors, status, message", [
    ((503, 503, 503), 503, "Gemini is overloaded right now. Try again in a minute."),
    ((429, 429, 429), 429, "Gemini's free-tier limit was hit on every model. Try again in a minute."),
    ((SLOW, SLOW, SLOW), 503, "Gemini didn't answer in time on any model. Try again in a minute."),
    ((504, 504, 504), 503, "Gemini didn't answer in time on any model. Try again in a minute."),
    ((500, 502, 500), 503, "Gemini had a server error on every model. Try again in a minute."),
    ((404, 404, 404), 422, "Gemini doesn't have any of the models in your settings. "
                           "Check GEMINI_MODEL and GEMINI_FALLBACK_MODELS in the .env file, then restart."),
    ((503, 429, 429), 503, "Every Gemini model was overloaded or at its free-tier limit. Try again in a minute."),
    ((503, SLOW, 429), 503, "Every Gemini model was overloaded or at its free-tier limit or too slow. "
                            "Try again in a minute."),
    ((404, 500, 404), 503, "Every Gemini model was failing with a server error or not found. Try again in a minute. "
                           "Check GEMINI_MODEL and GEMINI_FALLBACK_MODELS in the .env file, then restart."),
])
def test_when_no_model_answers_the_scan_waits_in_pending(client, gemini, errors, status, message):
    gemini.answers({model: [error, error] for model, error in zip(MODELS, errors, strict=True)})
    failed = scan(client)
    assert (failed.status_code, failed.json()["detail"], failed.json()["retry"]) == (status, message, True)
    assert list(dict.fromkeys(gemini.models_asked)) == list(MODELS)
    [entry] = pending_scans(client)
    assert (entry["status"], entry["last_error"], entry["photo"]) == ("failed", message, failed.json()["photo"])

    gemini.answers({"primary": [READ]})
    assert client.post(f"/api/pending/{entry['id']}/retry").json()["draft"]["store"] == "Lidl"


def test_default_models_and_how_each_is_asked(client, gemini, monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL")
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS")
    gemini.answers(429)
    scan(client)
    assert [(r.model, r.timeout, r.photo_detail, r.settings.get("thinkingConfig")) for r in gemini.requests] == [
        ("gemini-4-hydrogen", 120, ["MEDIA_RESOLUTION_ULTRA_HIGH"], {"thinking_level": "HIGH"}),
        ("gemini-3.5-flash-lite", 60, ["MEDIA_RESOLUTION_ULTRA_HIGH"], {"thinking_level": "HIGH"}),
        ("gemma-4-31b-it", 90, [None], None),
    ]
    assert {r.api_version for r in gemini.requests} == {"v1beta"}

    monkeypatch.setenv("GEMMA_TIMEOUT_SECONDS", "150")
    gemini.answers(429)
    scan(client)
    assert [r.timeout for r in gemini.requests] == [120, 60, 150]


WRONG_SUM = gemini_reply(3.0, [2.5])
REPLY_FIELDS = {"pending_id", "draft", "duplicate_id"}
DRAFT_FIELDS = {"store", "date", "total", "currency", "items", "model", "photo", "photos"}
ITEM_FIELDS = {"raw_name", "clean_name", "quantity", "unit_price", "line_total", "category_id", "category_source"}


@pytest.mark.parametrize("answers, asked, kept", [
    pytest.param({"primary": [gemini_reply(3.0, [2.5, 1.0, -0.5])]}, ["primary"], "primary", id="sum matches"),
    pytest.param({"primary": [gemini_reply(0, [])]}, ["primary"], "primary", id="not a receipt"),
    pytest.param({"primary": [WRONG_SUM], "backup-1": [gemini_reply(3.0, [2.5, 0.5])]},
                 ["primary", "backup-1"], "backup-1", id="second matches"),
    pytest.param({"primary": [gemini_reply(10.0, [9.0])], "backup-1": [gemini_reply(10.0, [5.0])]},
                 ["primary", "backup-1"], "primary", id="second is further off"),
    pytest.param({"primary": [gemini_reply(10.0, [5.0])], "backup-1": [gemini_reply(10.0, [9.0])]},
                 ["primary", "backup-1"], "backup-1", id="second is closer"),
    pytest.param({"primary": [WRONG_SUM], "backup-1": [gemini_reply(None, [2.5, 0.25])]},
                 ["primary", "backup-1"], "primary", id="second has no total"),
    pytest.param({"primary": [WRONG_SUM], "backup-1": [gemini_reply(0.1, [])]},
                 ["primary", "backup-1"], "primary", id="second has no items"),
    pytest.param({"primary": [WRONG_SUM], "backup-1": [gemini_reply(3.0, [3.5])]},
                 ["primary", "backup-1"], "primary", id="both equally far off"),
    pytest.param({"primary": [WRONG_SUM], "backup-1": [500, 500], "backup-2": [gemini_reply(3.0, [3.0])]},
                 ["primary", "backup-1", "backup-1", "backup-2"], "backup-2", id="second is down"),
    pytest.param({"primary": [429], "backup-1": [429], "backup-2": [WRONG_SUM]},
                 list(MODELS), "backup-2", id="last model"),
])
def test_wrong_sum_gets_a_second_reading(client, gemini, answers, asked, kept):
    gemini.answers(answers)
    draft = read_draft(client)
    assert draft["model"] == kept
    assert gemini.models_asked == asked
    assert len({(r.prompt, *r.photos) for r in gemini.requests}) == 1


@pytest.mark.parametrize("second", [gemini_reply(3.0, [3.0]), WRONG_SUM], ids=["second kept", "first kept"])
def test_scan_reply_has_no_internal_fields(client, gemini, second):
    gemini.answers({"primary": [WRONG_SUM], "backup-1": [second]})
    reply = scan(client).json()
    assert set(reply) == REPLY_FIELDS
    assert set(reply["draft"]) == DRAFT_FIELDS
    assert [set(item) for item in reply["draft"]["items"]] == [ITEM_FIELDS]


@pytest.mark.parametrize("error", [400, 403, 404, 429, 500, 504])
def test_failed_second_reading_keeps_the_first(client, gemini, error):
    gemini.answers({"primary": [WRONG_SUM], "backup-1": [error] * 2, "backup-2": [error] * 2})
    draft = read_draft(client)
    assert (draft["model"], draft["total"], len(draft["items"])) == ("primary", 3.0, 1)
    assert "backup-1" in gemini.models_asked


@pytest.mark.parametrize("error", [
    (400, "Bad request for test-key"),
    (403, "Consumer 'api_key:test-key' has been suspended."),
    ValueError("Illegal header value b'test-key'"),
])
@pytest.mark.parametrize("env_key", ["test-key", " test-key\n"])
def test_key_never_reaches_the_response_or_pending(client, gemini, monkeypatch, error, env_key):
    monkeypatch.setenv("GEMINI_API_KEY", env_key)
    gemini.answers({"primary": [error]})
    response = scan(client, PHOTO)
    assert gemini.requests[0].key == "test-key"
    assert "[key]" in response.json()["detail"]
    assert "test-key" not in response.text
    assert pending_scans(client)[0]["last_error"] == response.json()["detail"]
