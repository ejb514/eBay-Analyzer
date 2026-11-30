"""FastAPI app: JSON API plus the single-page UI in app/static."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import settings
from .ebay_client import CATEGORIES
from .providers import build_providers, parse_sales_csv
from .scoring import RATING_ORDER
from .service import Analyzer
from .store import Store

log = logging.getLogger("card-analyzer")
logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).parent / "static"
MAX_IMAGE_BYTES = 8 * 1024 * 1024


def make_analyzer() -> Analyzer:
    active, sold = build_providers(settings)
    return Analyzer(settings, Store(settings.db_path), active, sold)


analyzer = make_analyzer()


async def _watch_loop():
    interval = settings.watch_interval_minutes * 60
    while True:
        await asyncio.sleep(interval)
        try:
            n = await asyncio.to_thread(analyzer.check_all_watches)
            if n:
                log.info("watcher: %d new notification(s)", n)
        except Exception:
            log.exception("watcher run failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_watch_loop()) if settings.watch_interval_minutes > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Card Deal Analyzer", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config():
    return {
        "active_provider": analyzer.active.name, "sold_provider": analyzer.sold.name,
        "has_ebay_keys": settings.has_ebay_keys, "lookback_days": settings.comp_lookback_days,
        "watch_interval_minutes": settings.watch_interval_minutes, "categories": list(CATEGORIES),
        "ratings": RATING_ORDER,
    }


@app.post("/api/analyze")
async def analyze(title: str = Form(""), grader: str = Form(""), grade: str = Form(""),
                  category: str = Form("any"), image: UploadFile | None = File(None)):
    img = None
    if image is not None and image.filename:
        img = await image.read()
        if len(img) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "Image is larger than 8 MB.")
    try:
        result = await asyncio.to_thread(
            analyzer.analyze, title or None, img, grader or None, grade or None, CATEGORIES.get(category, ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return result.to_dict()


# ---------- watchlist ----------
class WatchIn(BaseModel):
    title: str
    grader: str | None = None
    grade: str | None = None
    category: str = "any"
    max_price: float | None = None
    min_rating: str | None = None


class WatchPatch(BaseModel):
    active: bool | None = None
    max_price: float | None = None
    min_rating: str | None = None


@app.get("/api/watches")
def list_watches():
    return analyzer.store.list_watches()


@app.post("/api/watches")
async def add_watch(w: WatchIn):
    if not w.title.strip():
        raise HTTPException(400, "A title is needed to watch a card.")
    if w.min_rating and w.min_rating not in RATING_ORDER:
        raise HTTPException(400, f"min_rating must be one of {RATING_ORDER}")
    watch_id = await asyncio.to_thread(
        analyzer.create_watch, w.title.strip(), w.grader or None, w.grade or None,
        CATEGORIES.get(w.category, ""), w.max_price, w.min_rating or None)
    return analyzer.store.get_watch(watch_id)


@app.patch("/api/watches/{watch_id}")
def patch_watch(watch_id: int, p: WatchPatch):
    if not analyzer.store.get_watch(watch_id):
        raise HTTPException(404)
    fields = p.model_dump(exclude_unset=True)
    if "active" in fields:
        fields["active"] = int(fields["active"])
    analyzer.store.update_watch(watch_id, **fields)
    return analyzer.store.get_watch(watch_id)


@app.delete("/api/watches/{watch_id}")
def delete_watch(watch_id: int):
    analyzer.store.delete_watch(watch_id)
    return {"ok": True}


@app.post("/api/watches/check")
async def check_now():
    n = await asyncio.to_thread(analyzer.check_all_watches)
    return {"new_notifications": n}


# ---------- notifications ----------
@app.get("/api/notifications")
def notifications(unread_only: bool = False):
    return {"unread": analyzer.store.unread_count(),
            "items": analyzer.store.list_notifications(unread_only=unread_only)}


class ReadIn(BaseModel):
    ids: list[int] | None = None


@app.post("/api/notifications/read")
def mark_read(r: ReadIn):
    analyzer.store.mark_read(r.ids)
    return {"unread": analyzer.store.unread_count()}


# ---------- sold-data import ----------
@app.post("/api/sales/import")
async def import_sales(file: UploadFile = File(...)):
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    sales = parse_sales_csv(text, source=f"csv:{file.filename}")
    added = analyzer.store.add_sales(sales)
    return {"parsed": len(sales), "added": added}
