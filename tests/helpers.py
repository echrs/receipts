import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
CHECKS_JS = ROOT / "static" / "checks.js"


def jpeg(image, **options):
    out = io.BytesIO()
    image.save(out, format="JPEG", **options)
    return out.getvalue()


PHOTO = jpeg(Image.new("RGB", (100, 100), "white"))


def gemini_reply(total=1.0, amounts=(1.0,), **changes):
    items = [{"raw_name": f"ITEM {n}", "clean_name": f"Item {n}", "quantity": 1,
              "line_total": amount, "category": "Other"}
             for n, amount in enumerate(amounts)]
    return json.dumps(
        {"store": "Lidl", "date": "2026-09-20", "total": total, "currency": "EUR", "items": items, **changes})


def scan(client, *photos, later=False):
    files = [("file", ("r.jpg", photo, "image/jpeg")) for photo in photos or [PHOTO]]
    return client.post("/api/scan", files=files, data={"later": "true"} if later else {})


def read_draft(client, *photos):
    response = scan(client, *photos)
    assert response.status_code == 200, response.text
    return response.json()["draft"]


def save(client, body, **changes):
    response = client.post("/api/receipts", json={**body, **changes})
    assert response.status_code == 200, response.text
    return get_receipt(client, response.json()["id"])


def get_receipt(client, receipt_id):
    return client.get(f"/api/receipts/{receipt_id}").json()


def category_ids(client):
    return {c["name"]: c["id"] for c in client.get("/api/categories").json()}


def add_receipt(client, date, store, items: list[tuple[str, float, str] | tuple[str, float, str, float]]):
    ids = category_ids(client)
    lines = []
    for name, amount, category, *optional_quantity in items:
        [quantity] = optional_quantity or [1]
        lines.append({"raw_name": name.upper(), "clean_name": name, "quantity": quantity,
                      "unit_price": amount / quantity, "line_total": amount, "category_id": ids[category]})
    total = round(sum(line["line_total"] for line in lines), 2)
    return save(client, {"store": store, "date": date, "total": total, "items": lines, "force": True})


def pending_scans(client):
    return client.get("/api/pending").json()


def run_checks_js(function, *calls):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = f"""
      const check = require({json.dumps(str(CHECKS_JS))})[{json.dumps(function)}];
      console.log(JSON.stringify({json.dumps(calls)}.map((args) => check(...args))));
    """
    return json.loads(subprocess.run([node, "-e", script], check=True, capture_output=True, text=True).stdout)


@contextmanager
def real_server(log_file, app_folder=ROOT, **env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with log_file.open("w") as out:
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(port)],
            cwd=app_folder, env={"PATH": os.environ["PATH"], "PYTHONUNBUFFERED": "1", **env},
            stdout=out, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(300):
                try:
                    httpx.get(f"{url}/api/categories")
                    break
                except httpx.TransportError:
                    time.sleep(0.05)
            yield url
        finally:
            server.terminate()
            server.wait(timeout=15)
