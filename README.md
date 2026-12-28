# Receipts

Take a photo of a shop receipt on your phone. The app shows your total spend, spend per category and top products. You can also search for one item, to answer "how much do we spend on cola?".

<p>
  <img src="docs/overview.png" width="280" alt="Overview screen: total for the month, change against last month, and spend per category">
  <img src="docs/review.png" width="280" alt="Check screen: store, date, total and each line of a scanned receipt, ready to correct">
</p>

The screenshots show made-up data.

**Your data:** receipts and photos are stored on your own PC. To read a receipt, the app sends its photos to Google Gemini's free tier. Google may use them to improve its products, unless you're in the EEA, Switzerland or the UK.

Built for Croatian receipts in euros. The interface is in English.

Built with Claude Code. I set the requirements, made the design decisions and tested it on my own data.

## How it works

1. **Scan.** Add up to 10 photos of one receipt. Gemini returns the store, date, total and every line as JSON.
2. **Check.** Fix anything misread. The app warns you if the lines don't add up to the total.
3. **Rules.** "Item name contains *cola* → Drinks". Rules beat Gemini's guess and also update saved receipts. They never change a category or name you set by hand.
4. **Overview.** See totals, categories and top products, search, or export to CSV.

If a model is overloaded or at its free limit, the app tries the next one. If the lines are more than 5 cents off the total, it reads the receipt again with another model and keeps the closer result. Scans you haven't saved wait in **Pending**, so a failed read never loses the photo.

CSV export URLs: `/api/export/items.csv` and `/api/export/receipts.csv`. Add `?period=this_month`, `prev_month` or `this_year` to limit the dates, or pick your own with `?period=custom&start=2026-09-01&end=2026-09-30`.

## Setup

You need Python 3.12 to 3.14. Macs need Apple silicon and macOS 14 or later.

```bash
git clone https://github.com/echrs/receipts.git
cd receipts
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

On Windows, use `.venv\Scripts\` instead of `.venv/bin/`.

### Try it without an API key

```bash
RECEIPTS_FAKE_EXTRACT=1 RECEIPTS_DB=/tmp/receipts-demo.db RECEIPTS_PHOTOS_DIR=/tmp/receipts-demo-photos \
  .venv/bin/uvicorn app.main:create_app --factory --port 8001
```

On Windows, set the three variables first, then run `uvicorn`.

Open http://localhost:8001 and scan any photo. You always get the same sample receipt, and nothing is sent to Gemini.

### Add your API key

```bash
cp .env.example .env
```

Get a free key at [aistudio.google.com](https://aistudio.google.com) and set it as `GEMINI_API_KEY` in `.env`.

## Run

```bash
.venv/bin/uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
```

Open http://localhost:8000 on the PC.

**There's no login.** Anyone on your home network can open the app. Don't expose this port to the internet.

### From your phone

1. Connect the phone to the same Wi-Fi as the PC.
2. Find the PC's address with `hostname -I` (Linux, use the first one), `ipconfig getifaddr en0` (macOS) or `ipconfig` (Windows).
3. Open `http://<that-address>:8000` on the phone.

If it can't connect, allow port 8000 through the PC's firewall. If an iPhone photo can't be read, set Settings → Camera → Formats → *Most Compatible*.

## Settings

These go in `.env`. Restart the app after a change.

- `GEMINI_MODEL`: the model to try first. The default is accurate but takes 10 to 30 seconds per receipt.
- `GEMINI_FALLBACK_MODELS`: the models to try next, in order.
- `PHOTO_RETENTION_DAYS`: **photos are deleted 90 days after you save a receipt**. The receipt itself stays. The app clears old photos when it starts, but never those of scans still in **Pending**. Use `never` to keep photos, or `0` to delete them on save.
- `RECEIPTS_ALLOWED_HOSTS`: your own domain, such as `receipts.example.com`. Only needed if you open the app through one. Separate several with commas.

To back up, stop the app and copy `receipts.db` and `photos/`.

## Run it on a server

[docs/server.md](docs/server.md) covers installing on Debian 13, updates, nightly backups and restore.

## Development

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check
.venv/bin/mypy
```

GitHub runs the same checks on every push and pull request. Set `RECEIPTS_FAKE_EXTRACT=fail` in the demo command to make every read fail.

## License

The code is under the [MIT license](LICENSE). The bundled model that turns photos upright is under Apache-2.0, see [app/models/NOTICE](app/models/NOTICE).
