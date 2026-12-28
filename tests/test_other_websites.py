import pytest

from .helpers import PHOTO, pending_scans, scan


def scan_from(client, host, origin=None):
    headers = {"Host": host} | ({"Origin": origin} if origin is not None else {})
    return client.post("/api/scan", files={"file": ("r.jpg", PHOTO)}, data={"later": "true"}, headers=headers)


@pytest.fixture
def allow_hosts(client, start_app, monkeypatch):
    def restart_with(setting):
        monkeypatch.setenv("RECEIPTS_ALLOWED_HOSTS", setting)
        return start_app()

    return restart_with


@pytest.mark.parametrize("host, origin", [
    ("localhost:8000", "http://localhost:8000"),
    ("127.0.0.1:8000", "http://127.0.0.1:8000"),
    ("[::1]:8000", "http://[::1]:8000"),
    ("192.168.1.20:8000", "http://192.168.1.20:8000"),
    ("100.101.102.103:8000", "http://100.101.102.103:8000"),
    ("[fd7a:115c:a1e0::1]:8000", "http://[fd7a:115c:a1e0::1]:8000"),
    ("minipc:8000", "http://minipc:8000"),
    ("MiniPC.local:8000", "http://minipc.local:8000"),
    ("minipc.lan:8000", "http://minipc.lan:8000"),
    ("minipc.home.arpa:8000", "http://minipc.home.arpa:8000"),
    ("minipc.internal:8000", "http://minipc.internal:8000"),
    ("minipc.tail1234.ts.net:8000", "http://minipc.tail1234.ts.net:8000"),
    ("minipc.tail1234.ts.net", "https://minipc.tail1234.ts.net"),
    ("minipc.tail1234.ts.net:443", "https://minipc.tail1234.ts.net"),
    ("minipc.tail1234.ts.net:8443", "https://minipc.tail1234.ts.net:8443"),
    ("minipc:80", "http://minipc"),
    ("localhost.:8000", "http://localhost.:8000"),
    ("minipc.tail1234.ts.net.", "https://minipc.tail1234.ts.net."),
    ("localhost:8000", None),
])
def test_app_works_at_home_and_tailscale_addresses(client, host, origin):
    assert client.get("/", headers={"Host": host}).status_code == 200
    assert scan_from(client, host, origin).status_code == 200
    assert len(pending_scans(client)) == 1


@pytest.mark.parametrize("origin", [
    "https://evil.example",
    "null",
    "",
    "http://localhost:3000",
    "http://localhost",
    "http://localhost.evil.example:8000",
    "http://[broken",
    "http://localhost:port",
])
def test_other_websites_cannot_change_anything(client, photo_files, origin):
    pending_id = scan(client, later=True).json()["pending_id"]
    before = pending_scans(client), photo_files()

    from_other_site = {"Host": "localhost:8000", "Origin": origin}
    refusals = [
        scan_from(client, "localhost:8000", origin),
        client.post(f"/api/pending/{pending_id}/retry", headers=from_other_site),
        client.delete(f"/api/pending/{pending_id}", headers=from_other_site),
    ]

    for refused in refusals:
        assert refused.status_code == 403
        assert "another website" in refused.json()["detail"]
    assert (pending_scans(client), photo_files()) == before


@pytest.mark.parametrize("host", [
    "evil.example:8000", "evil.example", "localhost.evil.example", "evilts.net", "127.0.0.1.evil.example",
    "[broken", "",
])
def test_unknown_addresses_cannot_read_or_change_anything(client, photo_files, host):
    for path in ("/", "/api/receipts", "/api/export/items.csv", "/static/app.js"):
        refused = client.get(path, headers={"Host": host})
        assert refused.status_code == 403
        assert "RECEIPTS_ALLOWED_HOSTS" in refused.json()["detail"]
    assert scan_from(client, host, f"http://{host}").status_code == 403
    assert photo_files() == set()


@pytest.mark.parametrize("setting", [
    "receipts.example.com", "other.example.com, Receipts.Example.com", "https://receipts.example.com/",
    "[broken, receipts.example.com",
])
def test_own_domain_works_once_it_is_allowed(client, allow_hosts, setting):
    host, origin = "receipts.example.com", "https://receipts.example.com"
    assert scan_from(client, host, origin).status_code == 403
    app = allow_hosts(setting)
    assert app.get("/", headers={"Host": host}).status_code == 200
    assert app.get("/", headers={"Host": "localhost:8000"}).status_code == 200
    assert scan_from(app, host, origin).status_code == 200
    assert scan_from(app, "evil.example", "https://evil.example").status_code == 403
    assert scan_from(app, host, "https://evil.example").status_code == 403


@pytest.mark.parametrize("setting, origin", [
    ("receipts.example.com", "https://receipts.example.com"),
    ("receipts.example.com:8443", "https://receipts.example.com:8443"),
])
def test_allowed_domain_works_behind_a_proxy_that_replaces_the_host(allow_hosts, setting, origin):
    app = allow_hosts(setting)
    assert scan_from(app, "127.0.0.1:8000", origin).status_code == 200
    assert scan_from(app, "127.0.0.1:8000", "https://receipts.example.com:9000").status_code == 403
