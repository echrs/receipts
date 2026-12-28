#!/usr/bin/env bash
# Install or update Receipts on Debian. Safe to re-run: it updates code and units, never data.
set -euo pipefail

APP_USER=receipts
APP_DIR=/opt/receipts
DATA_DIR=/var/lib/receipts
DEFAULTS=/etc/default/receipts
UNIT_DIR=/etc/systemd/system
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWARNING: %s\033[0m\n' "$*" >&2; }

if [[ $EUID -ne 0 ]]; then
  echo "Run this with sudo: sudo $0" >&2
  exit 1
fi
if [[ ! -f "$SRC_DIR/app/main.py" ]]; then
  echo "Can't find the app next to this script (looked in $SRC_DIR)." >&2
  exit 1
fi
if [[ "$SRC_DIR" == "$APP_DIR" ]]; then
  echo "Run install.sh from your copy of the receipts folder, not from $APP_DIR." >&2
  exit 1
fi

log "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv ca-certificates tzdata >/dev/null

log "Creating the $APP_USER user"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --no-create-home --shell /usr/sbin/nologin "$APP_USER"
fi

log "Copying the app to $APP_DIR"
install -d -m 755 "$APP_DIR"
for part in app static deploy; do
  rm -rf "${APP_DIR:?}/$part"
  cp -R "$SRC_DIR/$part" "$APP_DIR/$part"
done
cp "$SRC_DIR/requirements.txt" "$SRC_DIR/README.md" "$SRC_DIR/LICENSE" "$SRC_DIR/.env.example" "$APP_DIR/"
find "$APP_DIR" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$APP_DIR"
chmod -R u=rwX,go=rX "$APP_DIR"

log "Setting up the Python environment"
if [[ -x "$APP_DIR/.venv/bin/python" ]] && ! "$APP_DIR/.venv/bin/python" -c 'import sys' >/dev/null 2>&1; then
  warn "Existing virtualenv is broken (Python was probably upgraded); rebuilding it."
  rm -rf "$APP_DIR/.venv"
fi
[[ -d "$APP_DIR/.venv" ]] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"

log "Preparing data in $DATA_DIR"
install -d -o "$APP_USER" -g "$APP_USER" -m 750 "$DATA_DIR" "$DATA_DIR/photos"

if [[ ! -e "$DATA_DIR/.env" ]]; then
  if [[ -f "$SRC_DIR/.env" ]]; then
    cp "$SRC_DIR/.env" "$DATA_DIR/.env"
    echo "   copied .env"
  else
    cp "$SRC_DIR/.env.example" "$DATA_DIR/.env"
    warn "No .env found. Created $DATA_DIR/.env from the example: put your GEMINI_API_KEY in it."
  fi
fi

if [[ ! -e "$DATA_DIR/receipts.db" && -f "$SRC_DIR/receipts.db" ]]; then
  "$APP_DIR/.venv/bin/python" - "$SRC_DIR/receipts.db" "$DATA_DIR/receipts.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
  echo "   copied receipts.db"
  if [[ -d "$SRC_DIR/photos" ]]; then
    copied=0
    for photo in "$SRC_DIR"/photos/*; do
      [[ -f "$photo" ]] || continue
      target="$DATA_DIR/photos/$(basename "$photo")"
      if [[ ! -e "$target" ]]; then
        cp "$photo" "$target"
        copied=$((copied + 1))
      fi
    done
    echo "   copied $copied photos"
  fi
fi

chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
chmod 600 "$DATA_DIR/.env"

if [[ ! -e "$DEFAULTS" ]]; then
  install -m 644 "$APP_DIR/deploy/receipts.default" "$DEFAULTS"
fi
BACKUP_DIR=/var/backups/receipts
RECEIPTS_PORT=8000
# shellcheck source=/dev/null
. "$DEFAULTS"
install -d -o "$APP_USER" -g "$APP_USER" -m 700 "$BACKUP_DIR"

log "Installing systemd units"
for unit in receipts.service receipts-backup.service receipts-backup.timer; do
  install -m 644 "$APP_DIR/deploy/$unit" "$UNIT_DIR/$unit"
done

URL_HOST="$(hostname -I 2>/dev/null | awk '{print $1}')"
if command -v tailscale >/dev/null 2>&1; then
  TS_IP="$(tailscale ip -4 2>/dev/null | head -n1 || true)"
fi

failed=no
if [[ -d /run/systemd/system ]]; then
  systemctl daemon-reload
  systemctl enable --quiet receipts.service receipts-backup.timer
  systemctl restart receipts.service
  systemctl start receipts-backup.timer

  healthy=no
  for _ in $(seq 1 20); do
    if "$APP_DIR/.venv/bin/python" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$RECEIPTS_PORT/api/pending/count', timeout=2)" >/dev/null 2>&1; then
      healthy=yes
      break
    fi
    sleep 1
  done

  echo
  systemctl --no-pager --lines=5 status receipts.service || true
  echo
  systemctl --no-pager list-timers receipts-backup.timer || true
  echo
  if [[ $healthy == yes ]]; then
    log "Receipts is running"
  else
    failed=yes
    warn "The app didn't answer on port $RECEIPTS_PORT. Check: sudo journalctl -u receipts -n 50"
  fi
else
  warn "systemd isn't running here, so the service wasn't enabled or started."
  warn "Start it by hand: sudo -u $APP_USER env RECEIPTS_DATA_DIR=$DATA_DIR $APP_DIR/.venv/bin/uvicorn app.main:create_app --factory --app-dir $APP_DIR --host 0.0.0.0 --port $RECEIPTS_PORT"
fi

echo "   Local:     http://${URL_HOST:-<this-machine>}:$RECEIPTS_PORT"
if [[ -n "${TS_IP:-}" ]]; then
  echo "   Tailscale: http://$TS_IP:$RECEIPTS_PORT"
fi
echo "   Data:      $DATA_DIR   Backups: $BACKUP_DIR (nightly, keeping ${BACKUP_KEEP_DAYS:-14} days)"

[[ $failed == no ]] || exit 1
