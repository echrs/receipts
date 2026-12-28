# Run Receipts on a server

For any always-on Debian 13 machine. The installer sets up the app as a system service on port 8000, with a nightly backup.

- Code: `/opt/receipts`
- Your data (`receipts.db`, `photos/`, `.env`): `/var/lib/receipts`

**There's no login.** Keep the server on your home network or behind a firewall. Don't expose port 8000 to the internet.

## Install

**1. Get the code** onto the server:

```bash
ssh you@server
sudo apt update && sudo apt install git
git clone https://github.com/echrs/receipts.git ~/receipts
```

**2. Bring your data along.** Skip this if you're starting fresh. Do it before the first install, because the installer only copies data in when the server has none.

Stop the app on your PC. Then run this on the PC, from its `receipts` folder:

```bash
scp -r .env receipts.db photos you@server:~/receipts/
```

**3. Install**, on the server:

```bash
sudo ~/receipts/deploy/install.sh
```

It prints the service status and the URL when it's done.

**4. Add your API key** if you didn't bring a `.env`. Get one as in the [README](../README.md#add-your-api-key), then:

```bash
sudo -u receipts nano /var/lib/receipts/.env
sudo systemctl restart receipts
```

**5. Delete the copies** if you did step 2. First open the app and check that your receipts show up. Run this on the server, never on your PC:

```bash
rm -r ~/receipts/.env ~/receipts/receipts.db ~/receipts/photos
```

## Update

This never overwrites your data.

```bash
cd ~/receipts
git pull
sudo deploy/install.sh
```

## Day to day

- Logs: `sudo journalctl -u receipts -f`
- Restart: `sudo systemctl restart receipts`
- API key and [app settings](../README.md#settings): `/var/lib/receipts/.env`. Restart after a change.
- Port, backup folder and how long backups are kept: `/etc/default/receipts`. Restart after a change. If you change `BACKUP_DIR`, re-run the installer instead, so the folder gets the right owner.
- Firewall (`ufw`), home network only: `sudo ufw allow from 192.168.1.0/24 to any port 8000 proto tcp`. Change the address range to match yours.
- Away from home: install [Tailscale](https://tailscale.com/download) on the server and your phone, with the same account. Then open `http://<server's Tailscale IP>:8000`.
- Your own domain: set `RECEIPTS_ALLOWED_HOSTS=receipts.example.com` in `/var/lib/receipts/.env`, then restart. If the address you open has a port, include it. Machine names, IP addresses, `.local` and `.ts.net` work without this.

## Backups

Every night around 03:30, the server saves the database, photos and `.env` to `/var/backups/receipts`. It deletes backups older than 14 days. After a successful backup, it also deletes photos older than `PHOTO_RETENTION_DAYS`.

To keep backups on a second disk, set `BACKUP_DIR=/mnt/backup/receipts` in `/etc/default/receipts` and re-run the installer.

To run a backup now and see its log:

```bash
sudo systemctl start receipts-backup && sudo journalctl -u receipts-backup -n 3
```

Backups contain your API key, so only root and the `receipts` user can read the folder.

## Restore

Replace the file name with the backup you want.

```bash
sudo systemctl stop receipts
mkdir /tmp/restore && sudo tar xzf /var/backups/receipts/receipts-2026-09-25_033012.tar.gz -C /tmp/restore
sudo cp /tmp/restore/receipts/receipts.db /var/lib/receipts/receipts.db
sudo rm -f /var/lib/receipts/receipts.db-wal /var/lib/receipts/receipts.db-shm
sudo cp -a /tmp/restore/receipts/photos/. /var/lib/receipts/photos/
sudo chown -R receipts:receipts /var/lib/receipts
sudo systemctl start receipts
sudo rm -rf /tmp/restore
```

If you need the API key back, it's in `/tmp/restore/receipts/.env` until the last command. Read it with `sudo cat`.
