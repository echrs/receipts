import base64
import json
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app

SETTING_PREFIXES = ("RECEIPTS_", "GEMINI_", "GEMMA_", "PHOTO_RETENTION_", "BACKUP_")


@pytest.fixture(autouse=True)
def ignore_developer_settings(tmp_path_factory, monkeypatch):
    for name in [n for n in os.environ if n.startswith(SETTING_PREFIXES)]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("RECEIPTS_DATA_DIR", str(tmp_path_factory.mktemp("no-dotenv")))


@pytest.fixture
def start_app(tmp_path):
    return lambda: TestClient(create_app(tmp_path / "receipts.db", tmp_path / "photos"))


@pytest.fixture
def client(start_app, monkeypatch):
    monkeypatch.setenv("RECEIPTS_FAKE_EXTRACT", "1")
    with start_app() as c:
        yield c


@pytest.fixture
def photo_files(tmp_path):
    return lambda: {path.name for path in (tmp_path / "photos").iterdir()}


class Clock:
    def __init__(self):
        self.now = datetime.now(UTC)
        self.waits = []

    def set(self, date_or_utc_moment):
        moment = date_or_utc_moment
        if not isinstance(moment, datetime):
            moment = datetime(moment.year, moment.month, moment.day, hour=12)
        self.now = moment.replace(tzinfo=UTC)

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()

    class FakeDate(date):
        @classmethod
        def today(cls):
            return clock.now.astimezone().date()

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now.astimezone(tz) if tz else clock.now.astimezone().replace(tzinfo=None)

    replacements = {date: FakeDate, datetime: FakeDatetime, time.sleep: clock.sleep}
    for module in [m for name, m in sys.modules.items() if name.split(".")[0] == "app"]:
        for name, value in list(vars(module).items()):
            if isinstance(value, (type, type(time.sleep))) and value in replacements:
                monkeypatch.setattr(module, name, replacements[value])
    monkeypatch.setattr(time, "sleep", clock.sleep)
    return clock


type ErrorCode = int
type ReceiptJson = str
type Answer = ReceiptJson | ErrorCode | tuple[ErrorCode, str] | Exception | Callable[[], Answer]


class FakeGemini:
    def __init__(self):
        self.requests = []
        self.script = {}

    def answers(self, script: Answer | dict[str, list[Answer]]):
        self.script = {m: list(a) for m, a in script.items()} if isinstance(script, dict) else script
        self.requests = []

    @property
    def models_asked(self):
        return [r.model for r in self.requests]

    def handle(self, request):
        body = json.loads(request.read())
        *photos, prompt = body["contents"][0]["parts"]
        version, _, model = request.url.path.removesuffix(":generateContent").strip("/").split("/")
        self.requests.append(SimpleNamespace(
            model=model, api_version=version, key=request.headers["x-goog-api-key"],
            timeout=request.extensions["timeout"]["read"], prompt=prompt["text"],
            photos=[base64.urlsafe_b64decode(p["inlineData"]["data"]) for p in photos],
            photo_detail=[p.get("mediaResolution", {}).get("level") for p in photos],
            settings=body["generationConfig"],
        ))
        answer = self.script[model].pop(0) if isinstance(self.script, dict) else self.script
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            answer = (answer, f"error {answer}")
        if isinstance(answer, tuple):
            code, message = answer
            return httpx.Response(code, json={"error": {"code": code, "message": message, "status": "X"}})
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": answer}]}}]})


@pytest.fixture
def gemini(client, clock, monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _, request: fake.handle(request))
    monkeypatch.delenv("RECEIPTS_FAKE_EXTRACT")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "primary")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "backup-1, backup-2")
    return fake
