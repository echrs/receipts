import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .helpers import ROOT, add_receipt

INSTALL_WITHOUT_OWNER_OPTIONS = (
    'args=(); while (($#)); do case "$1" in -o|-g) shift 2;; *) args+=("$1"); shift;; esac; done; '
    'exec /usr/bin/install "${args[@]}"'
)

PYTHON3_THAT_CREATES_A_STAND_IN_VENV = (
    'mkdir -p "$3/bin"; printf "#!/bin/sh\\nexit 0\\n" > "$3/bin/pip"; '
    'printf "#!/bin/sh\\n[ \\$1 = - ] && exec /usr/bin/python3 \\"\\$@\\"\\n" > "$3/bin/python"; '
    'printf "exit $HEALTH_CHECK_EXIT\\n" >> "$3/bin/python"; chmod +x "$3"/bin/*'
)

STAND_INS = {
    "apt-get": "exit 0",
    "useradd": "exit 0",
    "chown": "exit 0",
    "sleep": "exit 0",
    "hostname": "echo 192.0.2.10",
    "tailscale": "exit 1",
    "systemctl": 'case "$*" in *status*) echo "receipts.service status shown";; esac',
    "install": INSTALL_WITHOUT_OWNER_OPTIONS,
    "python3": PYTHON3_THAT_CREATES_A_STAND_IN_VENV,
}


@pytest.fixture
def app_dir(tmp_path):
    path = tmp_path / "installed"
    path.mkdir()
    return path


@pytest.fixture
def data_dir(tmp_path):
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def install(tmp_path, app_dir, data_dir):
    source, bin_dir = tmp_path / "source", tmp_path / "bin"
    bin_dir.mkdir()
    for part in ("app", "static", "deploy"):
        shutil.copytree(ROOT / part, source / part, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("requirements.txt", "README.md", "LICENSE", ".env.example"):
        shutil.copy(ROOT / name, source / name)
    for name, body in STAND_INS.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (bin_dir / name).chmod(0o755)

    hide_real_system_folders = ["--tmpfs", "/opt", "--tmpfs", "/var", "--tmpfs", "/etc", "--tmpfs", "/run"]
    keep_debian_awk_link = ["--ro-bind-try", "/etc/alternatives", "/etc/alternatives"]
    sandbox = ["bwrap", "--unshare-user", "--uid", "0", "--gid", "0", "--ro-bind", "/", "/", "--dev", "/dev",
               *hide_real_system_folders, *keep_debian_awk_link,
               "--dir", "/etc/default", "--dir", "/etc/systemd/system", "--dir", "/run/systemd/system",
               "--bind", str(app_dir), "/opt/receipts", "--bind", str(data_dir), "/var/lib/receipts",
               "--ro-bind", str(source), "/opt/source", "--ro-bind", str(bin_dir), "/opt/bin"]
    if not shutil.which("bwrap") or subprocess.run([*sandbox, "true"], capture_output=True).returncode:
        pytest.skip("bubblewrap is not available")

    def run(healthy):
        env = {"PATH": f"/opt/bin:{os.environ['PATH']}", "HEALTH_CHECK_EXIT": "0" if healthy else "1"}
        script = [*sandbox, "/opt/source/deploy/install.sh"]
        return subprocess.run(script, env=env, capture_output=True, text=True, timeout=60)

    return run


def test_install_succeeds_when_the_app_answers(install):
    result = install(healthy=True)
    assert result.returncode == 0, result.stderr
    assert "Receipts is running" in result.stdout


def test_install_fails_after_showing_help_when_the_app_does_not_answer(install):
    result = install(healthy=False)
    assert "didn't answer on port 8000. Check: sudo journalctl -u receipts" in result.stderr
    assert "receipts.service status shown" in result.stdout
    assert "http://192.0.2.10:8000" in result.stdout
    assert "Data:      /var/lib/receipts" in result.stdout
    assert result.returncode == 1


def test_license_is_installed_with_the_app(install, app_dir):
    assert install(healthy=True).returncode == 0
    assert (app_dir / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()


def test_installing_again_keeps_receipts_saved_since(install, tmp_path, data_dir):
    def app_on(folder):
        return TestClient(create_app(folder / "receipts.db", folder / "photos"))

    def stores():
        return [r["store"] for r in app_on(data_dir).get("/api/receipts").json()]

    add_receipt(app_on(tmp_path / "source"), "2026-09-01", "Brought along", [("Milk", 1, "Dairy")])
    assert install(healthy=True).returncode == 0
    assert stores() == ["Brought along"]

    add_receipt(app_on(data_dir), "2026-09-02", "Saved on the server", [("Milk", 1, "Dairy")])
    assert install(healthy=True).returncode == 0
    assert stores() == ["Saved on the server", "Brought along"]
