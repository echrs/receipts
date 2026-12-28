import csv
import io
import logging
import os
import sqlite3
import uuid
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import addresses, db, extract, images, pending, photos, receipts, rules, stats
from .photos import PHOTO_NAME_PATTERN

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
MAX_UPLOAD_MB = 30
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_PHOTOS_PER_SCAN = 10
READ_ONLY_METHODS = ("GET", "HEAD", "OPTIONS")
SCAN_NOT_PENDING = "That scan is no longer pending."
ALLOW_THIS_ADDRESS = "If this is your own address for the app, add it to RECEIPTS_ALLOWED_HOSTS in .env and restart."
UNKNOWN_HOST = f"The app doesn't know this address. {ALLOW_THIS_ADDRESS}"
OTHER_WEBSITE = f"Refused, because this came from another website. {ALLOW_THIS_ADDRESS}"


class RuleIn(BaseModel):
    pattern: str
    is_regex: bool = False
    category_id: int
    clean_name: str | None = None


def show_app_logs() -> None:
    app_log = logging.getLogger("app")
    app_log.setLevel(logging.INFO)
    if not app_log.hasHandlers():
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s: %(name)s: %(message)s"))
        app_log.addHandler(handler)


def create_app(db_path: Path | str | None = None, photos_dir: Path | str | None = None) -> FastAPI:
    show_app_logs()
    data_dir = Path(os.environ.get("RECEIPTS_DATA_DIR") or ROOT)
    load_dotenv(data_dir / ".env")
    db_path = Path(db_path or os.environ.get("RECEIPTS_DB") or data_dir / "receipts.db")
    photos_dir = Path(photos_dir or os.environ.get("RECEIPTS_PHOTOS_DIR") or data_dir / "photos")
    photos_dir.mkdir(parents=True, exist_ok=True)

    conn = db.connect(db_path)
    try:
        db.init(conn)
        photos.delete_expired_photos(conn, photos_dir, photos.configured_retention_days())
    finally:
        conn.close()

    app = FastAPI(title="Receipts")

    @app.middleware("http")
    async def revalidate_app_files(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    allowed_hosts = addresses.configured_allowed_hosts()

    @app.middleware("http")
    async def refuse_other_websites(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if not addresses.is_known_host(host, allowed_hosts):
            return JSONResponse({"detail": UNKNOWN_HOST}, status_code=403)
        changes_data = request.method not in READ_ONLY_METHODS
        if changes_data and origin is not None and not addresses.is_own_origin(origin, host, allowed_hosts):
            return JSONResponse({"detail": OTHER_WEBSITE}, status_code=403)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.mount("/photos", StaticFiles(directory=photos_dir), name="photos")

    def get_conn():
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    def check_photo_name(name: str) -> None:
        if not PHOTO_NAME_PATTERN.match(name):
            raise HTTPException(400, "Invalid photo name.")

    def photo_path(name: str) -> Path:
        check_photo_name(name)
        return photos_dir / name

    def period_from(request: Request, default: str = "this_month") -> stats.Period:
        q = request.query_params
        try:
            start = date.fromisoformat(q["start"]) if q.get("start") else None
            end = date.fromisoformat(q["end"]) if q.get("end") else None
            return stats.period_range(q.get("period", default), date.today(), start, end)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    def pending_or_404(conn, entry_id: int) -> dict:
        try:
            return pending.get(conn, entry_id)
        except pending.NotFound as e:
            raise HTTPException(404, SCAN_NOT_PENDING) from e

    def receipt_or_404(conn, receipt_id: int) -> dict:
        receipt = receipts.get(conn, receipt_id)
        if not receipt:
            raise HTTPException(404, "Receipt not found.")
        return receipt

    def review_payload(conn, entry: dict) -> dict:
        active_rules = rules.load(conn)
        draft = dict(entry["draft"], photo=entry["photo"], photos=entry["photos"])
        draft["items"] = [rules.apply_to_item(active_rules, i) for i in draft["items"]]
        return {
            "pending_id": entry["id"],
            "draft": draft,
            "duplicate_id": receipts.find_duplicate(conn, draft["store"], draft["date"], draft["total"]),
        }

    def run_extraction(conn, entry: dict):
        discarded_or_saved_while_reading = HTTPException(404, SCAN_NOT_PENDING)
        paths = [photo_path(name) for name in entry["photos"]]
        try:
            try:
                jpegs = [path.read_bytes() for path in paths]
            except FileNotFoundError as e:
                raise extract.ExtractionError("A photo for this scan is missing. Discard it and scan again.") from e
            draft = extract.extract(jpegs, db.categories(conn))
        except extract.ExtractionError as e:
            try:
                pending.mark_failed(conn, entry["id"], str(e))
            except pending.NotFound:
                raise discarded_or_saved_while_reading from e
            return JSONResponse(
                {
                    "detail": str(e),
                    "photo": entry["photo"],
                    "photos": entry["photos"],
                    "pending_id": entry["id"],
                    "retry": True,
                },
                status_code=e.status,
            )
        try:
            entry = pending.mark_ready(conn, entry["id"], draft)
        except pending.NotFound as e:
            raise discarded_or_saved_while_reading from e
        return review_payload(conn, entry)

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/categories")
    def list_categories(conn=Depends(get_conn)):
        return db.categories(conn)

    @app.post("/api/scan")
    def scan(files: list[UploadFile] = File(..., alias="file"), later: bool = Form(False), conn=Depends(get_conn)):
        if len(files) > MAX_PHOTOS_PER_SCAN:
            raise HTTPException(
                400, f"Too many photos. You can add up to {MAX_PHOTOS_PER_SCAN} photos for one receipt."
            )
        jpegs = []
        for upload in files:
            data = upload.file.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"That photo is too large (max {MAX_UPLOAD_MB} MB).")
            try:
                jpegs.append(images.prepare_image(data))
            except images.UnreadableImage as e:
                raise HTTPException(400, str(e)) from e
        names = []
        for jpeg in jpegs:
            name = f"{uuid.uuid4().hex}.jpg"
            photo_path(name).write_bytes(jpeg)
            names.append(name)
        entry = pending.create(conn, names)
        if later:
            return {"pending_id": entry["id"], "status": entry["status"]}
        return run_extraction(conn, entry)

    @app.get("/api/pending")
    def list_pending(conn=Depends(get_conn)):
        return [
            {
                "id": e["id"],
                "photo": e["photo"],
                "photos": e["photos"],
                "status": e["status"],
                "last_error": e["last_error"],
                "attempts": e["attempts"],
                "created_at": e["created_at"],
                "store": (e["draft"] or {}).get("store"),
                "date": (e["draft"] or {}).get("date"),
                "total": (e["draft"] or {}).get("total"),
            }
            for e in pending.list_all(conn)
        ]

    @app.get("/api/pending/count")
    def pending_count(conn=Depends(get_conn)):
        return {"count": pending.count(conn)}

    @app.get("/api/pending/{entry_id}")
    def get_pending(entry_id: int, conn=Depends(get_conn)):
        entry = pending_or_404(conn, entry_id)
        if entry["status"] != pending.READY:
            raise HTTPException(409, "This scan hasn't been read yet. Retry it first.")
        return review_payload(conn, entry)

    @app.post("/api/pending/{entry_id}/retry")
    def retry_pending(entry_id: int, conn=Depends(get_conn)):
        return run_extraction(conn, pending_or_404(conn, entry_id))

    @app.delete("/api/pending/{entry_id}")
    def discard_pending(entry_id: int, conn=Depends(get_conn)):
        try:
            entry = pending.delete(conn, entry_id)
        except pending.NotFound as e:
            raise HTTPException(404, SCAN_NOT_PENDING) from e
        if not receipts.find_id_by_any_photo(conn, entry["photo"]):
            for name in entry["photos"]:
                photo_path(name).unlink(missing_ok=True)
        return {"ok": True}

    @app.get("/api/receipts")
    def list_receipts(conn=Depends(get_conn)):
        return receipts.list_all(conn)

    @app.post("/api/receipts")
    def create_receipt(body: receipts.ReceiptIn, conn=Depends(get_conn)):
        scanned_photos: list[str] = []
        if body.photo:
            check_photo_name(body.photo)
        with db.write_lock(conn):
            if body.photo:
                saved_id = receipts.find_id_by_any_photo(conn, body.photo)
                if saved_id:
                    return JSONResponse(
                        {"detail": "This photo already belongs to a saved receipt.", "receipt_id": saved_id},
                        status_code=409,
                    )
                entry = pending.find_by_any_photo(conn, body.photo)
                scanned_photos = entry["photos"] if entry else [body.photo]
            duplicate_id = receipts.find_duplicate(conn, body.store, body.date.isoformat(), body.total)
            if duplicate_id and not body.force:
                return JSONResponse(
                    {
                        "detail": "A receipt from this store, date and total is already saved.",
                        "duplicate_id": duplicate_id,
                    },
                    status_code=409,
                )
            try:
                receipt_id = receipts.create(conn, body, scanned_photos)
            except receipts.InvalidReceipt as e:
                raise HTTPException(400, str(e)) from e
        if photos.configured_retention_days() == 0:
            photos.delete_expired_photos(conn, photos_dir, 0)
        return {"id": receipt_id}

    @app.get("/api/receipts/{receipt_id}")
    def get_receipt(receipt_id: int, conn=Depends(get_conn)):
        return receipt_or_404(conn, receipt_id)

    @app.put("/api/receipts/{receipt_id}")
    def update_receipt(receipt_id: int, body: receipts.ReceiptIn, conn=Depends(get_conn)):
        receipt_or_404(conn, receipt_id)
        try:
            receipts.update(conn, receipt_id, body)
        except receipts.InvalidReceipt as e:
            raise HTTPException(400, str(e)) from e
        return receipt_or_404(conn, receipt_id)

    @app.delete("/api/receipts/{receipt_id}")
    def delete_receipt(receipt_id: int, conn=Depends(get_conn)):
        receipt = receipt_or_404(conn, receipt_id)
        receipts.delete(conn, receipt_id)
        for name in receipt["photos"]:
            photo_path(name).unlink(missing_ok=True)
        return {"ok": True}

    @app.get("/api/overview")
    def get_overview(request: Request, conn=Depends(get_conn)):
        return stats.overview(conn, period_from(request))

    @app.get("/api/categories/{category_id}/detail")
    def get_category(category_id: int, request: Request, conn=Depends(get_conn)):
        detail = stats.category_detail(conn, category_id, period_from(request))
        if not detail:
            raise HTTPException(404, "Category not found.")
        return detail

    @app.get("/api/search")
    def search(request: Request, q: str = "", conn=Depends(get_conn)):
        return stats.search(conn, q, period_from(request))

    def csv_response(name: str, rows: sqlite3.Cursor) -> Response:
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([column[0] for column in rows.description])
        writer.writerows(rows)
        filename = f"receipts-{name}-{date.today().isoformat()}.csv"
        return Response(
            out.getvalue().encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/export/items.csv")
    def export_items(request: Request, conn=Depends(get_conn)):
        return csv_response("items", stats.export_items(conn, period_from(request, "all")))

    @app.get("/api/export/receipts.csv")
    def export_receipts(request: Request, conn=Depends(get_conn)):
        return csv_response("receipts", stats.export_receipts(conn, period_from(request, "all")))

    @app.get("/api/unsorted")
    def get_unsorted(conn=Depends(get_conn)):
        return stats.unsorted(conn)

    @app.get("/api/rules")
    def list_rules(conn=Depends(get_conn)):
        return rules.load(conn)

    def save_rule(conn, body: RuleIn, rule_id: int | None) -> dict:
        try:
            rule_id = rules.save(conn, rule_id, body.pattern, body.is_regex, body.category_id, body.clean_name)
        except rules.InvalidRule as e:
            raise HTTPException(400, str(e)) from e
        except rules.NotFound as e:
            raise HTTPException(404, "Rule not found.") from e
        return {"id": rule_id, "updated_items": rules.reapply_all(conn)}

    @app.post("/api/rules")
    def create_rule(body: RuleIn, conn=Depends(get_conn)):
        return save_rule(conn, body, None)

    @app.put("/api/rules/{rule_id}")
    def update_rule(rule_id: int, body: RuleIn, conn=Depends(get_conn)):
        return save_rule(conn, body, rule_id)

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: int, conn=Depends(get_conn)):
        rules.delete(conn, rule_id)
        return {"ok": True}

    return app
