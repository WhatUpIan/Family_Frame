"""Per-frame settings, private guest intake, approvals and display assets."""
import hashlib
import io
import re
import secrets
import shutil
import sqlite3
import time
from contextlib import closing, contextmanager, nullcontext, suppress
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import qrcode
from fastapi import HTTPException, Query, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, StrictInt, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

if __package__:
    from . import capacity, sharing
else:
    import capacity, sharing

EDITION = "4.2"
Mode = Literal["personal", "business"]
MAX_PENDING = 50
MAX_PROMOS = 12
MAX_UPLOAD = 10 * 1024**2
RESERVE = 64 * 1024**2


def setup(db):
    if __package__:
        from . import staff
    else:
        import staff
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
        CREATE TABLE IF NOT EXISTS promotion_schedules(
            id TEXT PRIMARY KEY, schedule TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS guest_policy(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), hours INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS guest_expiry(
            id TEXT PRIMARY KEY NOT NULL, expires REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS guest_expiry_due ON guest_expiry(expires);
        CREATE TRIGGER IF NOT EXISTS guest_expiry_clear AFTER DELETE ON business_photos
            BEGIN DELETE FROM guest_expiry WHERE id=OLD.id; END;
    """)
    staff.setup(db)
    sharing.setup(db)
    # Optional health counters are separate from the original inbox format.
    # An older installation can keep processing if these tables are unavailable.
    with suppress(sqlite3.Error):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS intake_times(
                job INTEGER PRIMARY KEY, received INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS intake_totals(
                kind TEXT PRIMARY KEY, since INTEGER NOT NULL,
                completed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
                last_completed INTEGER, last_failed INTEGER);
            INSERT OR IGNORE INTO intake_totals(kind,since) VALUES
                ('personal',strftime('%s','now')),('guests',strftime('%s','now'));
        """)
    with suppress(sqlite3.Error):
        db.execute("""CREATE TABLE IF NOT EXISTS usage_monthly(
            month TEXT PRIMARY KEY, since INTEGER,
            personal_messages INTEGER NOT NULL DEFAULT 0, personal_attachments INTEGER NOT NULL DEFAULT 0,
            guest_messages INTEGER NOT NULL DEFAULT 0, guest_attachments INTEGER NOT NULL DEFAULT 0,
            approved INTEGER NOT NULL DEFAULT 0, rejected INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID""")
        # Only the installation month carries a start marker. An earlier
        # receipt in inbox is never evidence of historical monthly usage.
        now = int(time.time())
        db.execute("""INSERT INTO usage_monthly(month,since)
                      SELECT ?,? WHERE NOT EXISTS (SELECT 1 FROM usage_monthly)""",
                   (usage_month(now), now))


def usage_month(stamp):
    return time.strftime("%Y-%m", time.gmtime(stamp))


def record_usage(db, *, message=None, added=0, guest=False, approved=0, rejected=0, stamp=None):
    """Best effort inside the caller's existing write transaction. Store counts only."""
    with suppress(sqlite3.Error):
        first = 0
        if added:
            # The inbox retains (message, part) after downloads and failures.
            # An earlier part, even before a mode change, consumes the message.
            total, = db.execute("SELECT count(*) FROM inbox WHERE message=?", (message,)).fetchone()
            first = int(total == added)
        month = usage_month(time.time() if stamp is None else stamp)
        personal, guests = ((0, 0), (first, added)) if guest else ((first, added), (0, 0))
        db.execute("""INSERT INTO usage_monthly(month,personal_messages,personal_attachments,
                        guest_messages,guest_attachments,approved,rejected) VALUES(?,?,?,?,?,?,?)
                      ON CONFLICT(month) DO UPDATE SET
                        personal_messages=personal_messages+excluded.personal_messages,
                        personal_attachments=personal_attachments+excluded.personal_attachments,
                        guest_messages=guest_messages+excluded.guest_messages,
                        guest_attachments=guest_attachments+excluded.guest_attachments,
                        approved=approved+excluded.approved,rejected=rejected+excluded.rejected""",
                   (month, *personal, *guests, approved, rejected))


def set_mode(db, mode):
    db.execute("""INSERT INTO display_settings(singleton,mode,revision) VALUES(1,?,?)
                  ON CONFLICT(singleton) DO UPDATE SET mode=excluded.mode,revision=excluded.revision""",
               (mode, secrets.token_hex(8)))


def enabled(db):
    return db.execute("SELECT mode FROM display_settings").fetchone() == ("business",)


def check_view(db, request):
    expected = request.headers.get("X-Frame-Mode")
    actual = "business" if enabled(db) else "personal"
    if expected and expected != actual:
        raise HTTPException(409, "Gallery mode changed. Refresh to continue.")
    return actual


def library(db):
    return "business_photos" if enabled(db) else "photos"


def require_business(db):
    if not enabled(db):
        raise HTTPException(409, "This frame is in Personal mode. Refresh to see the current gallery.")


def space(gallery):
    try:
        return shutil.disk_usage(gallery.db.parent).free >= RESERVE
    except OSError:
        return False


def accepting(gallery, incoming=0):
    # Preserve backup space for new submissions. Jobs already accepted keep
    # their original free-space check and can still complete.
    return space(gallery) and capacity.available(gallery, incoming)


def enqueue(gallery, payload, sender):
    """Reserve the existing deduplication key. Only Personal downloads use inbox.url."""
    try:
        caption = " ".join((payload.get("text") or "").split())[:100]
        parts = [(i, part["url"]) for i, part in enumerate((payload.get("media") or [])[:10])
                 if (part.get("content_type") or "image/").startswith("image/")]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400)
    command = caption.upper()
    if not parts and command not in (sharing.AGREE,sharing.WITHDRAW):
        return
    intake = getattr(gallery, "family_intake", nullcontext) if parts else nullcontext
    with intake() as membership, closing(gallery.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        guest = enabled(db)
        tag = sharing.author(db,payload,guest)
        denied = guest and sharing.blocked(db,tag)
        if not parts:
            sharing.command(db,payload,tag,command,allowed=not denied and (guest or bool(sender)),guest=guest)
            return
        if denied:
            return
        if guest:
            if len(payload["to"]) != 1 or not accepting(gallery):
                return
            remaining = MAX_PENDING - db.execute(
                "SELECT (SELECT count(*) FROM review_queue)+(SELECT count(*) FROM guest_jobs)"
            ).fetchone()[0]
        elif not sender:
            return
        received = int(time.time())
        added = 0
        for part, url in parts:
            if guest and remaining <= 0:
                break
            values = (None, None, None) if guest else (url, sender, caption)
            result = db.execute("INSERT OR IGNORE INTO inbox(message,part,url,sender,caption) VALUES(?,?,?,?,?)",
                                (payload["id"], part, *values))
            if result.rowcount:
                added += 1
                sharing.queued(db,result.lastrowid,tag,guest,membership)
                with suppress(sqlite3.Error):
                    db.execute("INSERT OR IGNORE INTO intake_times VALUES(?,?)",
                               (result.lastrowid, received))
            if guest and result.rowcount:
                db.execute("INSERT INTO guest_jobs(job,url,caption) VALUES(?,?,?)",
                           (result.lastrowid, url, caption))
                remaining -= 1
        if added:
            record_usage(db, message=payload["id"], added=added, guest=guest, stamp=received)
    return bool(added)


def expiry_hours(db):
    row = db.execute("SELECT hours FROM guest_policy WHERE singleton=1").fetchone()
    return row[0] if row else 0


def start_lifetime(db, key, hours):
    if hours:
        db.execute("INSERT INTO guest_expiry VALUES(?,?)", (key, time.time() + 3600 * hours))


def guest_filter():
    """Exclude due guests on TV even if the worker is busy with a download."""
    return "id NOT IN (SELECT id FROM guest_expiry WHERE expires<=?)", (time.time(),)


def expire_guests(db, now):
    # Bound each worker pass and avoid a write lock when no photos are due.
    due = db.execute("SELECT id FROM guest_expiry WHERE expires<=? ORDER BY expires LIMIT 8",
                     (now,)).fetchall()
    if not due:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        for key, in due:
            # Re-check membership under the lock. A manual removal clears the
            # deadline so a restored photo cannot be immediately removed again.
            moved = db.execute("""INSERT OR IGNORE INTO business_removed
                                  SELECT p.* FROM business_photos p JOIN guest_expiry e USING(id)
                                  WHERE p.id=? AND e.expires<=?""", (key, now))
            if moved.rowcount:
                db.execute("DELETE FROM business_photos WHERE id=?", (key,))


def next_job(gallery):
    with closing(gallery.connect()) as db:
        now = time.time()
        expire_guests(db, now)
        return db.execute("""SELECT rowid AS job,url,sender,caption,attempts,0 FROM inbox
                             WHERE url IS NOT NULL AND due<=?
                             UNION ALL SELECT job,url,NULL,caption,attempts,1 FROM guest_jobs
                             WHERE due<=? ORDER BY job LIMIT 1""", (now, now)).fetchone()


def record_outcome(db, job, guest, *, failed=False):
    # Already inside the worker's write transaction. Never wait on another
    # connection or retain message IDs, captions, phone numbers or URLs.
    field = "failed" if failed else "completed"
    with suppress(sqlite3.Error):
        db.execute("DELETE FROM intake_times WHERE job=?", (job,))
    with suppress(sqlite3.Error):
        db.execute(f"UPDATE intake_totals SET {field}={field}+1,last_{field}=? WHERE kind=?",
                   (int(time.time()), "guests" if guest else "personal"))


def complete(gallery, jpeg, sender, caption, job=None, guest=False):
    # Destination is fixed at intake, even if mode changes mid-download.
    intake = getattr(gallery, "family_intake", nullcontext) if job is not None and not guest else nullcontext
    with intake() as membership, closing(gallery.connect()) as db, db:
        key = secrets.token_hex(24)
        if guest:
            if not space(gallery):
                db.execute("UPDATE guest_jobs SET due=? WHERE job=?", (time.time()+60, job))
                return
            if db.execute("DELETE FROM guest_jobs WHERE job=?", (job,)).rowcount:
                db.execute("INSERT INTO review_queue VALUES(?,?,?)", (key, caption, jpeg))
                sharing.complete(db,job,key,guest=True)
                record_outcome(db, job, guest)
        else:
            if job is not None and not db.execute(
                "UPDATE inbox SET url=NULL,sender=NULL,caption=NULL WHERE rowid=? AND url IS NOT NULL",
                (job,)
            ).rowcount:
                return
            db.execute("INSERT INTO photos VALUES(?,?,?,?)", (key, sender, caption, jpeg))
            if job is not None:
                sharing.complete(db,job,key,guest=False,membership=membership)
                record_outcome(db, job, guest)


def retry(gallery, job, attempts, guest):
    with closing(gallery.connect()) as db, db:
        if attempts >= 4:
            sql = ("DELETE FROM guest_jobs WHERE job=?" if guest else
                   "UPDATE inbox SET url=NULL,sender=NULL,caption=NULL WHERE rowid=? AND url IS NOT NULL")
            if db.execute(sql, (job,)).rowcount:
                db.execute("DELETE FROM store_jobs WHERE job=?", (job,))
                record_outcome(db, job, guest, failed=True)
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


class Expiry(BaseModel, extra="forbid"):
    hours: StrictInt = Field(ge=0, le=720)


class Schedule(BaseModel, extra="forbid"):
    """Local dates are inclusive. Weekdays use Monday=0. End times are exclusive."""
    timezone: str = Field(max_length=64, pattern=r"^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$")
    weekdays: list[StrictInt] = Field(min_length=1, max_length=7)
    start_date: str | None = None
    end_date: str | None = None
    start_time: str | None = Field(None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end_time: str | None = Field(None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def check_bounds(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose a valid time zone.")
        if len(set(self.weekdays)) != len(self.weekdays) or any(d not in range(7) for d in self.weekdays):
            raise ValueError("Choose each weekday once.")
        for value in (self.start_date, self.end_date):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Use dates in YYYY-MM-DD format.")
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("The last day must be on or after the first.")
        if self.start_time or self.end_time:
            if not (self.start_time and self.end_time) or self.start_time == self.end_time:
                raise ValueError("Set two different times or leave both blank for all day.")
        return self

    def allows(self, now):
        local = datetime.fromtimestamp(now, ZoneInfo(self.timezone))
        day = local.date()
        if self.start_time:
            minute = local.strftime("%H:%M")
            if self.start_time < self.end_time:
                if not self.start_time <= minute < self.end_time:
                    return False
            elif minute < self.end_time:
                # After midnight, finish the previous day's overnight shift.
                day -= timedelta(days=1)
            elif minute < self.start_time:
                return False
        return (day.weekday() in self.weekdays
                and (not self.start_date or day.isoformat() >= self.start_date)
                and (not self.end_date or day.isoformat() <= self.end_date))


class Visibility(BaseModel, extra="forbid"):
    active: bool
    schedule: Schedule | None = None
    version: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")


def timing_version(active, raw):
    # Eligibility changes with the clock. Only a saved edit should conflict.
    return hashlib.sha256(f"{active}:{raw}".encode()).hexdigest()[:24]


def check_timing(db, key, version):
    if version is None:  # Existing dashboards send the active flag alone.
        return
    row = db.execute("""SELECT p.active,s.schedule FROM promotions p
                       LEFT JOIN promotion_schedules s ON s.id=p.id WHERE p.id=?""", (key,)).fetchone()
    if not row:
        raise HTTPException(404)
    if timing_version(*row) != version:
        raise HTTPException(409, "This slide changed elsewhere. Close the editor and refresh before trying again.")


def save_schedule(db, key, schedule):
    if schedule is None:
        db.execute("DELETE FROM promotion_schedules WHERE id=?", (key,))
    else:
        db.execute("INSERT OR REPLACE INTO promotion_schedules VALUES(?,?)",
                   (key, schedule.model_dump_json()))


def promotion_rows(db, key=None):
    sql = """SELECT p.id,p.title,p.active,s.schedule FROM promotions p
             LEFT JOIN promotion_schedules s ON s.id=p.id"""
    rows = (db.execute(sql + " WHERE p.id=?", (key,)) if key is not None
            else db.execute(sql + " ORDER BY p.rowid"))
    now = time.time()
    for k, title, active, raw in rows:
        item = dict(id=k, title=title, active=bool(active), version=timing_version(active, raw))
        try:
            schedule = Schedule.model_validate_json(raw) if raw is not None else None
        except ValidationError:
            # A missing time zone or damaged rule must never turn into an all-day slide.
            yield dict(item, eligible=False, schedule=None, invalid_schedule=True)
            continue
        yield dict(item, eligible=bool(active) and (schedule is None or schedule.allows(now)),
                   schedule=schedule)


def active_promotions(db):
    if not enabled(db):
        return []
    return [item["id"] for item in promotion_rows(db) if item["eligible"]]


def promotion_active(db, key):
    return enabled(db) and any(item["eligible"] for item in promotion_rows(db, key))


def pending_guests(db):
    return [dict(id=k, caption=c, can_block=bool(known), store_allowed=bool(agreed))
            for k,c,known,agreed in db.execute(f"""SELECT q.id,q.caption,s.author IS NOT NULL,
                q.id IN ({sharing.ELIGIBLE}) FROM review_queue q
                LEFT JOIN store_media s ON s.photo=q.id ORDER BY q.rowid""", (sharing.TERMS,))]


def pending_jpeg(db, key):
    row = db.execute("SELECT jpeg FROM review_queue WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404)
    return Response(row[0], media_type="image/jpeg")


def approve_guest(db, key, caption, agreed=False):
    """Caller holds a write transaction and checked the current Business role."""
    caption = " ".join(caption.split())
    if not db.execute("""INSERT INTO business_photos
                         SELECT id,'Guest',?,jpeg FROM review_queue WHERE id=?""",
                      (caption, key)).rowcount:
        raise HTTPException(404)
    start_lifetime(db, key, expiry_hours(db))
    sharing.edited(db,key,agreed)
    db.execute("DELETE FROM review_queue WHERE id=?", (key,))
    record_usage(db, approved=1)


def reject_guest(db, key):
    if not db.execute("DELETE FROM review_queue WHERE id=?", (key,)).rowcount:
        raise HTTPException(404)
    db.execute("DELETE FROM store_media WHERE photo=?", (key,))
    record_usage(db, rejected=1)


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


def mount(app, household, gallery_for, frame_number=None):
    @contextmanager
    def studio(home, write=False, adding=0):
        gallery = gallery_for(home)
        with closing(gallery.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            require_business(db)
            if adding and not accepting(gallery, adding):
                raise HTTPException(507, "Storage is low. Contact your administrator.")
            yield db

    @app.get("/mode")
    def current_mode(request: Request, home=household):
        with closing(gallery_for(home).connect()) as db:
            return {"mode": check_view(db, request)}

    @app.put("/mode")
    def switch(body: Switch, request: Request, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check_view(db, request)
            set_mode(db, body.mode)
        return {"mode": body.mode}

    def assigned_number(home):
        # Reset and pairing operations may hold the registry while opening
        # a gallery. Finish the registry lookup before taking a gallery lock.
        return frame_number(home) if frame_number else None

    def review_status(db, home, number):
        jobs = db.execute("SELECT count(*) FROM guest_jobs").fetchone()[0]
        return dict(pending=pending_guests(db), processing=jobs, capacity=MAX_PENDING,
                    low_space=not accepting(gallery_for(home)), expiry_hours=expiry_hours(db),
                    number=number)

    @app.get("/business/review")
    def review(home=household):
        number = assigned_number(home)
        with studio(home) as db:
            return review_status(db, home, number)

    @app.get("/business/guest-qr")
    def guest_qr(home=household):
        number = assigned_number(home)
        with studio(home):
            if not number or not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
                raise HTTPException(409, "Ask your organizer to check the photo number before printing.")
        out = io.BytesIO()
        qrcode.make("sms:" + number, box_size=24).save(out, format="PNG")
        return Response(out.getvalue(), media_type="image/png")

    @app.put("/business/expiry")
    def update_expiry(body: Expiry, home=household):
        with studio(home, True) as db:
            db.execute("INSERT OR REPLACE INTO guest_policy VALUES(1,?)", (body.hours,))
        return {"ok": True}

    @app.get("/business")
    def overview(home=household):
        number = assigned_number(home)
        with studio(home) as db:
            corner, scale, opacity, frequency, logo = db.execute(
                "SELECT corner,scale,opacity,frequency,logo IS NOT NULL FROM display_settings"
            ).fetchone()
            promos = list(promotion_rows(db))
            return dict(corner=corner, scale=scale, opacity=opacity, frequency=frequency,
                        logo=bool(logo), promotions=promos, **review_status(db, home, number))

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
        with studio(home, True, len(data)) as db:
            db.execute("UPDATE display_settings SET logo=?,revision=?", (data, secrets.token_hex(8)))
            sharing.web(db,"logo",sharing.accepted(request))
        return {"ok": True}

    @app.delete("/business/logo")
    def remove_logo(home=household):
        with studio(home, True) as db:
            db.execute("UPDATE display_settings SET logo=NULL,revision=?", (secrets.token_hex(8),))
            sharing.web(db,"logo",False)
        return {"ok": True}

    @app.get("/business/review/{key}")
    def pending_image(key: str, home=household):
        with studio(home) as db:
            return pending_jpeg(db, key)

    @app.post("/business/review/{key}")
    def approve(key: str, body: Approval, request: Request, home=household):
        with studio(home, True) as db:
            approve_guest(db, key, body.caption,sharing.accepted(request))
        return {"ok": True}

    @app.post("/business/review/{key}/block")
    def block(key: str, home=household):
        with studio(home, True) as db:
            sharing.block_guest(db,key)
        return {"ok": True}

    @app.delete("/business/review/{key}")
    def reject(key: str, home=household):
        with studio(home, True) as db:
            reject_guest(db, key)
        return {"ok": True}

    @app.post("/business/promotions")
    async def promote(request: Request, title: str, active: bool = True,
                      schedule: str | None = Query(None, max_length=1024), home=household):
        title = " ".join(title.split())
        if not 1 <= len(title) <= 60:
            raise HTTPException(400, "Give your slide a title of up to 60 characters.")
        try:
            plan = Schedule.model_validate_json(schedule) if schedule is not None else None
        except ValidationError:
            raise HTTPException(400, "Check the time zone, days and times for this slide.")
        data = await upload(request)
        key = "p" + secrets.token_hex(24)
        with studio(home, True, len(data)) as db:
            if db.execute("SELECT count(*) FROM promotions").fetchone()[0] >= MAX_PROMOS:
                raise HTTPException(409, "Remove a slide before adding more. Each frame holds 12.")
            # Publish atomically so a scheduled upload never appears outside its window.
            db.execute("INSERT INTO promotions VALUES(?,?,?,?)", (key, title, active, data))
            sharing.web(db,key,sharing.accepted(request))
            if plan:
                save_schedule(db, key, plan)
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
            check_timing(db, key, body.version)
            if not db.execute("UPDATE promotions SET active=? WHERE id=?", (body.active, key)).rowcount:
                raise HTTPException(404)
            if "schedule" in body.model_fields_set:
                save_schedule(db, key, body.schedule)
        return {"ok": True}

    @app.delete("/business/promotions/{key}")
    def remove_promo(key: str, version: str | None = None, home=household):
        with studio(home, True) as db:
            check_timing(db, key, version)
            if not db.execute("DELETE FROM promotions WHERE id=?", (key,)).rowcount:
                raise HTTPException(404)
            sharing.web(db,key,False)
            save_schedule(db, key, None)
        return {"ok": True}
