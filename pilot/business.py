"""Per-frame settings, private guest intake, approvals and display assets."""
import io
import secrets
import shutil
import time
from contextlib import closing, contextmanager
from typing import Literal

from fastapi import HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

EDITION = "3.0"
Mode = Literal["personal", "business"]
MAX_PENDING = 50
MAX_PROMOS = 12
MAX_UPLOAD = 10 * 1024**2
RESERVE = 64 * 1024**2


def setup(db):
    # The absence of a settings row means Personal, including all upgraded frames.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS display_settings(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            mode TEXT NOT NULL CHECK(mode IN ('personal','business')),
            revision TEXT NOT NULL, logo BLOB, corner TEXT DEFAULT 'top-right',
            scale INTEGER DEFAULT 16, opacity INTEGER DEFAULT 85, frequency INTEGER DEFAULT 3);
        CREATE TABLE IF NOT EXISTS guest_jobs(
            job INTEGER PRIMARY KEY, url TEXT NOT NULL, caption TEXT,
            attempts INTEGER DEFAULT 0, due REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS review_queue(id TEXT PRIMARY KEY, caption TEXT, jpeg BLOB);
        CREATE TABLE IF NOT EXISTS business_photos(
            id TEXT PRIMARY KEY, sender TEXT, caption TEXT, jpeg BLOB);
        CREATE TABLE IF NOT EXISTS business_removed(
            id TEXT PRIMARY KEY, sender TEXT, caption TEXT, jpeg BLOB);
        CREATE TABLE IF NOT EXISTS promotions(
            id TEXT PRIMARY KEY, title TEXT, active INTEGER NOT NULL, jpeg BLOB);
    """)


def set_mode(db, mode):
    db.execute("""INSERT INTO display_settings(singleton,mode,revision) VALUES(1,?,?)
                  ON CONFLICT(singleton) DO UPDATE SET mode=excluded.mode,revision=excluded.revision""",
               (mode, secrets.token_hex(8)))


def enabled(db):
    return db.execute("SELECT mode FROM display_settings").fetchone() == ("business",)


def library(db):
    return "business_photos" if enabled(db) else "photos"


def require_business(db):
    if not enabled(db):
        raise HTTPException(409, "This frame is in Personal mode. Refresh to see the current gallery.")


def space(gallery):
    return shutil.disk_usage(gallery.db.parent).free >= RESERVE


def enqueue(gallery, payload, sender):
    """Reserve the existing deduplication key. Only Personal downloads use inbox.url."""
    try:
        caption = " ".join((payload.get("text") or "").split())[:100]
        parts = [(i, part["url"]) for i, part in enumerate((payload.get("media") or [])[:10])
                 if (part.get("content_type") or "image/").startswith("image/")]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400)
    if not parts:
        return
    with closing(gallery.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        guest = enabled(db)
        if guest:
            if len(payload["to"]) != 1 or not space(gallery):
                return
            remaining = MAX_PENDING - db.execute(
                "SELECT (SELECT count(*) FROM review_queue)+(SELECT count(*) FROM guest_jobs)"
            ).fetchone()[0]
        elif not sender:
            return
        for part, url in parts:
            if guest and remaining <= 0:
                break
            values = (None, None, None) if guest else (url, sender, caption)
            result = db.execute("INSERT OR IGNORE INTO inbox(message,part,url,sender,caption) VALUES(?,?,?,?,?)",
                                (payload["id"], part, *values))
            if guest and result.rowcount:
                db.execute("INSERT INTO guest_jobs(job,url,caption) VALUES(?,?,?)",
                           (result.lastrowid, url, caption))
                remaining -= 1


def next_job(gallery):
    with closing(gallery.connect()) as db:
        now = time.time()
        return db.execute("""SELECT rowid AS job,url,sender,caption,attempts,0 FROM inbox
                             WHERE url IS NOT NULL AND due<=?
                             UNION ALL SELECT job,url,NULL,caption,attempts,1 FROM guest_jobs
                             WHERE due<=? ORDER BY job LIMIT 1""", (now, now)).fetchone()


def complete(gallery, jpeg, sender, caption, job=None, guest=False):
    # Destination is fixed at intake, even if mode changes mid-download.
    with closing(gallery.connect()) as db, db:
        key = secrets.token_hex(24)
        if guest:
            if not space(gallery):
                db.execute("UPDATE guest_jobs SET due=? WHERE job=?", (time.time()+60, job))
                return
            if db.execute("DELETE FROM guest_jobs WHERE job=?", (job,)).rowcount:
                db.execute("INSERT INTO review_queue VALUES(?,?,?)", (key, caption, jpeg))
        else:
            if job is not None and not db.execute(
                "UPDATE inbox SET url=NULL,sender=NULL,caption=NULL WHERE rowid=? AND url IS NOT NULL",
                (job,)
            ).rowcount:
                return
            db.execute("INSERT INTO photos VALUES(?,?,?,?)", (key, sender, caption, jpeg))


def retry(gallery, job, attempts, guest):
    with closing(gallery.connect()) as db, db:
        if attempts >= 4:
            sql = ("DELETE FROM guest_jobs WHERE job=?" if guest else
                   "UPDATE inbox SET url=NULL,sender=NULL,caption=NULL WHERE rowid=?")
            db.execute(sql, (job,))
        else:
            table = "guest_jobs" if guest else "inbox"
            db.execute(f"UPDATE {table} SET attempts=attempts+1,due=? WHERE rowid=?",
                       (time.time() + 5 * 3**attempts, job))


class Switch(BaseModel):
    mode: Mode


class Preferences(BaseModel):
    corner: Literal["top-left", "top-right", "bottom-left", "bottom-right"]
    scale: int = Field(ge=6, le=30)
    opacity: int = Field(ge=15, le=100)


class Rotation(BaseModel):
    frequency: Literal[1, 3, 5, 10]


class Approval(BaseModel):
    caption: str = Field(max_length=100)


class Visibility(BaseModel):
    active: bool


def convert(raw, logo):
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as image:
        if image.width * image.height > 32000000:
            raise ValueError
        image = ImageOps.exif_transpose(image).convert("RGBA" if logo else "RGB")
        image.thumbnail((720, 360) if logo else (1920, 1080), Image.Resampling.LANCZOS)
        image.info.clear()
        out = io.BytesIO()
        image.save(out, "PNG" if logo else "JPEG", quality=92)
        return out.getvalue()


async def upload(request, logo=False):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Choose an image under 10 MB.")
        raw.extend(chunk)
    try:
        return await run_in_threadpool(convert, raw, logo)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "Choose a readable JPEG, PNG or WebP up to 32 megapixels.")


def mount(app, household, gallery_for):
    @contextmanager
    def studio(home, write=False, adding=False):
        gallery = gallery_for(home)
        with closing(gallery.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            require_business(db)
            if adding and not space(gallery):
                raise HTTPException(507, "Storage is low. Contact your administrator.")
            yield db

    @app.put("/mode")
    def switch(body: Switch, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            set_mode(db, body.mode)
        return {"mode": body.mode}

    @app.get("/business")
    def overview(home=household):
        with studio(home) as db:
            corner, scale, opacity, frequency, logo = db.execute(
                "SELECT corner,scale,opacity,frequency,logo IS NOT NULL FROM display_settings"
            ).fetchone()
            queue = [dict(id=k, caption=c) for k,c in db.execute(
                "SELECT id,caption FROM review_queue ORDER BY rowid")]
            promos = [dict(id=k, title=t, active=bool(a)) for k,t,a in db.execute(
                "SELECT id,title,active FROM promotions ORDER BY rowid")]
            jobs = db.execute("SELECT count(*) FROM guest_jobs").fetchone()[0]
            return dict(corner=corner, scale=scale, opacity=opacity, frequency=frequency,
                        logo=bool(logo), pending=queue, promotions=promos, processing=jobs,
                        capacity=MAX_PENDING, low_space=not space(gallery_for(home)))

    @app.put("/business")
    def preferences(body: Preferences, home=household):
        with studio(home, True) as db:
            db.execute("UPDATE display_settings SET corner=?,scale=?,opacity=?,revision=?",
                       (body.corner, body.scale, body.opacity, secrets.token_hex(8)))
        return {"ok": True}

    @app.put("/business/rotation")
    def rotation(body: Rotation, home=household):
        with studio(home, True) as db:
            db.execute("UPDATE display_settings SET frequency=?", (body.frequency,))
        return {"ok": True}

    @app.get("/business/logo")
    def logo(home=household):
        with studio(home) as db:
            data = db.execute("SELECT logo FROM display_settings").fetchone()[0]
            if data is None:
                raise HTTPException(404)
            return Response(data, media_type="image/png")

    @app.put("/business/logo")
    async def add_logo(request: Request, home=household):
        data = await upload(request, logo=True)
        with studio(home, True, True) as db:
            db.execute("UPDATE display_settings SET logo=?,revision=?", (data, secrets.token_hex(8)))
        return {"ok": True}

    @app.delete("/business/logo")
    def remove_logo(home=household):
        with studio(home, True) as db:
            db.execute("UPDATE display_settings SET logo=NULL,revision=?", (secrets.token_hex(8),))
        return {"ok": True}

    @app.get("/business/review/{key}")
    def pending_image(key: str, home=household):
        with studio(home) as db:
            row = db.execute("SELECT jpeg FROM review_queue WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg")

    @app.post("/business/review/{key}")
    def approve(key: str, body: Approval, home=household):
        with studio(home, True) as db:
            caption = " ".join(body.caption.split())
            if not db.execute("""INSERT INTO business_photos
                                 SELECT id,'Guest',?,jpeg FROM review_queue WHERE id=?""",
                              (caption, key)).rowcount:
                raise HTTPException(404)
            db.execute("DELETE FROM review_queue WHERE id=?", (key,))
        return {"ok": True}

    @app.delete("/business/review/{key}")
    def reject(key: str, home=household):
        with studio(home, True) as db:
            if not db.execute("DELETE FROM review_queue WHERE id=?", (key,)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.post("/business/promotions")
    async def promote(request: Request, title: str, home=household):
        title = " ".join(title.split())
        if not 1 <= len(title) <= 60:
            raise HTTPException(400, "Give your slide a title of up to 60 characters.")
        data = await upload(request)
        key = "p" + secrets.token_hex(24)
        with studio(home, True, True) as db:
            if db.execute("SELECT count(*) FROM promotions").fetchone()[0] >= MAX_PROMOS:
                raise HTTPException(409, "Remove a slide before adding more. Each frame holds 12.")
            db.execute("INSERT INTO promotions VALUES(?,?,1,?)", (key, title, data))
        return {"id": key}

    @app.get("/business/promotions/{key}")
    def promotion(key: str, home=household):
        with studio(home) as db:
            row = db.execute("SELECT jpeg FROM promotions WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg")

    @app.put("/business/promotions/{key}")
    def visibility(key: str, body: Visibility, home=household):
        with studio(home, True) as db:
            if not db.execute("UPDATE promotions SET active=? WHERE id=?", (body.active, key)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.delete("/business/promotions/{key}")
    def remove_promo(key: str, home=household):
        with studio(home, True) as db:
            if not db.execute("DELETE FROM promotions WHERE id=?", (key,)).rowcount:
                raise HTTPException(404)
        return {"ok": True}
