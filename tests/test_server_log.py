import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from .helpers import gemini_reply, read_draft, real_server

KEY = "secret-test-key"


def answer(line_total):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": gemini_reply(5.0, [line_total])}]}}]}


@pytest.fixture
def google():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            misread_sum = 200, answer(3.0)
            status, body = misread_sum if "/first:" in self.path else self.server.second_model_answer
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def scan_and_read_log(google, tmp_path):
    def run():
        settings = {
            "RECEIPTS_DATA_DIR": str(tmp_path), "GEMINI_API_KEY": KEY,
            "GEMINI_MODEL": "first", "GEMINI_FALLBACK_MODELS": "second",
            "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{google.server_port}",
        }
        with real_server(tmp_path / "server.log", **settings) as url, httpx.Client(base_url=url, timeout=60) as client:
            read_draft(client)
        return (tmp_path / "server.log").read_text()

    return run


def test_model_retry_is_logged_once_next_to_normal_uvicorn_lines(google, scan_and_read_log):
    google.second_model_answer = (200, answer(5.0))
    log = scan_and_read_log()
    assert log.count("retried with second") == 1
    assert log.count('"POST /api/scan HTTP/1.1" 200 OK') == 1
    assert log.count("INFO:     Application startup complete.") == 1
    assert KEY not in log


def test_api_key_is_hidden_when_google_quotes_it_back(google, scan_and_read_log):
    message = f"Consumer 'api_key:{KEY}' has been suspended."
    google.second_model_answer = (403, {"error": {"code": 403, "status": "X", "message": message}})
    log = scan_and_read_log()
    assert log.count("retry failed") == 1
    assert "[key]" in log
    assert KEY not in log
