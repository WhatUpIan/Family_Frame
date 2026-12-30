"""One-time Roku authorization. The QR contains only the user-facing challenge."""
import io
import json
import secrets
import time
from typing import Literal

import qrcode
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

if __package__:
    from . import sharing, store_review
else:
    import sharing, store_review


class Approval(BaseModel):
    terms: str | None = Field(default=None, max_length=32)
    code: str = Field(pattern=r"^[0-9]{8}$")
    name: str = Field(min_length=1, max_length=40)
    mode: Literal["personal","business"] | None = None


class Preferences(BaseModel):
    layout: int = Field(ge=0, le=3)
    frame: int = Field(ge=0, le=6)
    surround: int = Field(ge=0, le=2)
    caption: int = Field(ge=0, le=2)
    duration: int = Field(ge=0, le=3)


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS challenges(
            secret TEXT PRIMARY KEY, code TEXT UNIQUE, expires INTEGER, home TEXT, name TEXT);
        CREATE TABLE IF NOT EXISTS challenge_modes(
            secret TEXT PRIMARY KEY REFERENCES challenges(secret) ON DELETE CASCADE,
            mode TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS devices(
            id TEXT PRIMARY KEY, home TEXT, name TEXT, token TEXT UNIQUE, linked INTEGER);
        CREATE TABLE IF NOT EXISTS styles(home TEXT PRIMARY KEY, revision TEXT, prefs TEXT);
        CREATE TABLE IF NOT EXISTS overrides(number TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE IF NOT EXISTS original_owner(id INTEGER PRIMARY KEY, owner TEXT);
    """)
    store_review.setup(db)


def devices(db, home):
    return [dict(r) for r in db.execute(
        "SELECT id,name,linked FROM devices WHERE home=? ORDER BY linked", (home,))]


def style(db, home):
    r = db.execute("SELECT * FROM styles WHERE home=?", (home,)).fetchone()
    return dict(revision=r["revision"], options=json.loads(r["prefs"])) if r else None


def disconnect(db, home):
    db.execute("DELETE FROM challenges WHERE home=?", (home,))
    db.execute("DELETE FROM devices WHERE home=?", (home,))


def mount(app, registry, household, portal_url, reserved, digest, slides, on_pair=None, frame_mode=None):
    def base():
        if not portal_url:
            raise HTTPException(503, "Missing public domain")
        return portal_url

    @app.get("/tv.zip")
    def download():
        body = slides.package(dict(url=base(), token="", number="", pairing=True), original=True)
        return Response(body, media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="FamilyFrame-2.5-QR.zip"'})

    @app.post("/pair/start")
    def start(request: Request):
        url = base()
        secret = secrets.token_urlsafe(32)
        now = int(time.time())
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM challenges WHERE expires<=?", (now,))
            if db.execute("SELECT count(*) FROM challenges").fetchone()[0] >= 100:
                raise HTTPException(429)
            while True:
                code = f"{secrets.randbelow(100000000):08d}"
                if db.execute("INSERT OR IGNORE INTO challenges VALUES(?,?,?,NULL,NULL)",
                              (digest(secret), code, now+600)).rowcount:
                    break
            if request.headers.get("X-Framelee-Channel") == "amazon":
                db.execute("INSERT INTO store_challenges(secret) VALUES(?)", (digest(secret),))
                request.state.store = True
        return dict(code=code, secret=secret, page=url+"/")

    @app.get("/pair/qr/{code}")
    def qr(code: str, request: Request):
        with registry() as db:
            row = db.execute("""SELECT s.secret FROM challenges c LEFT JOIN store_challenges s
                ON c.secret=s.secret WHERE code=? AND expires>?""", (code,time.time())).fetchone()
            if not row:
                raise HTTPException(404)
            request.state.store = bool(row[0])
        data = io.BytesIO()
        qrcode.make(base()+"/#pair="+code, box_size=7, border=4).convert("RGB").save(data, format="PNG")
        return Response(data.getvalue(), media_type="image/png")

    @app.post("/pair/approve")
    def approve(body: Approval, home=household):
        if not body.name.strip():
            raise HTTPException(400, "Name this TV")
        with registry() as db:
            if not db.execute("""UPDATE challenges SET home=?, name=?
                WHERE code=? AND home IS NULL AND expires>? AND secret NOT IN
                (SELECT secret FROM store_challenges WHERE reviewer IS NOT NULL)""",
                (home,body.name.strip(),body.code,time.time())).rowcount:
                raise HTTPException(409, "Code expired or already used. Check the TV for a new code.")
            if db.execute("""SELECT 1 FROM store_challenges JOIN challenges USING(secret)
                WHERE code=?""", (body.code,)).fetchone() and body.terms != sharing.TERMS:
                # The enclosing write transaction rolls the tentative claim back.
                raise HTTPException(428, "Read and accept the content rules to connect this Amazon screen.")
            if frame_mode:
                mode = frame_mode(home)
                if body.mode and body.mode != mode:
                    raise HTTPException(409, "Frame mode changed. Refresh and check this TV before pairing.")
                db.execute("INSERT INTO challenge_modes SELECT secret,? FROM challenges WHERE code=?",
                           (mode,body.code))
        return {"ok": True}

    @app.post("/pair/poll")
    def poll(request: Request):
        header = request.headers.get("authorization","")
        if not header.startswith("Bearer "):
            raise HTTPException(401)
        key = digest(header[7:])
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM challenges WHERE secret=? AND expires>?",
                             (key,time.time())).fetchone()
            if not row:
                raise HTTPException(410)
            store = db.execute("SELECT 1 FROM store_challenges WHERE secret=?", (key,)).fetchone()
            request.state.store = bool(store)
            if not store and request.headers.get("X-Framelee-Channel")=="amazon":
                raise HTTPException(403)
            home = row["home"]
            if not home:
                return store_review.exchange(db, key, digest) or {"pending": True}
            token = secrets.token_urlsafe(36)
            number = reserved if home == "original" else db.execute(
                "SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]
            device = secrets.token_hex(12)
            db.execute("INSERT INTO devices VALUES(?,?,?,?,?)",
                       (device,home,row["name"],digest(token),int(time.time())))
            if store:
                db.execute("INSERT INTO store_devices VALUES(?,?)", (device,sharing.TERMS))
            if on_pair:
                approval = db.execute("SELECT mode FROM challenge_modes WHERE secret=?", (key,)).fetchone()
                if not approval:
                    # A challenge approved before this upgrade has no recorded audience.
                    # Ask for a new code rather than guessing who should see a gallery.
                    raise HTTPException(410, "Check the new code on this TV.")
                on_pair(home, device, approval[0])
            db.execute("DELETE FROM challenges WHERE secret=?", (key,))
        if store:
            return dict(pending=False, token=token)
        return dict(pending=False, token=token, number=number)

    @app.delete("/devices/{device}")
    def forget(device: str, home=household):
        with registry() as db:
            if not db.execute("DELETE FROM devices WHERE id=? AND home=?", (device,home)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.put("/style")
    def change(body: Preferences, home=household):
        options = [body.layout, body.frame, body.surround, body.caption, body.duration]
        with registry() as db:
            db.execute("INSERT OR REPLACE INTO styles VALUES(?,?,?)",
                       (home,secrets.token_hex(12),json.dumps(options)))
        return {"ok": True}
