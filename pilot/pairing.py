"""One-time TV authorization. The QR contains only the user-facing challenge."""
import io
import json
import secrets
import time
from contextlib import closing
from typing import Literal

import qrcode
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

if __package__:
    from . import business, family_sharing as family, sharing, store_review
else:
    import business, family_sharing as family, sharing, store_review


class Approval(BaseModel):
    terms: str | None = Field(default=None, max_length=32)
    code: str = Field(pattern=r"^[0-9]{8}$")
    name: str = Field(min_length=1, max_length=40)
    mode: Literal["personal","business"] | None = None
    agreement: Literal["phone","tv"] | None = None
    context: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    version: str | None = Field(default=None, max_length=32)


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


def cancel_pending(db, home):
    # Verified privacy copies may predate family remote requests.
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='family_tv_requests'").fetchone():
        db.execute("DELETE FROM challenges WHERE secret IN (SELECT secret FROM family_tv_requests WHERE home=?)",
                   (home,))
    db.execute("DELETE FROM challenges WHERE home=?", (home,))


def disconnect(db, home):
    cancel_pending(db, home)
    db.execute("DELETE FROM devices WHERE home=?", (home,))


def amazon(request):
    channels = request.headers.getlist("X-Framelee-Channel")
    if channels and channels != ["amazon"]:
        raise HTTPException(403)
    return bool(channels)


def authorize(users, key, home, mode):
    users.execute("UPDATE challenges SET home=? WHERE secret=?", (home,key))
    users.execute("INSERT INTO challenge_modes VALUES(?,?)", (key,mode))


def mount(app, registry, household, portal_url, reserved, digest, slides, identify, family_id, gallery_for,
          check_household):
    if __package__:
        from . import displays, family_tv
    else:
        import displays, family_tv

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
        request.state.store = amazon(request)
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
            if request.state.store:
                db.execute("INSERT INTO store_challenges(secret) VALUES(?)", (digest(secret),))
                if family_tv.capable(request):
                    db.execute("INSERT INTO family_pairs(secret,capability) VALUES(?,?)",
                               (digest(secret),family.VERSION))
        return dict(code=code, secret=secret, page=url+"/")

    @app.get("/pair/qr/{code}")
    def qr(code: str, request: Request):
        channel = amazon(request)
        with registry() as db:
            row = db.execute("""SELECT s.secret FROM challenges c LEFT JOIN store_challenges s
                ON c.secret=s.secret WHERE code=? AND expires>?""", (code,time.time())).fetchone()
            if not row:
                raise HTTPException(404)
            if channel and not row[0]:
                raise HTTPException(403)
            request.state.store = bool(row[0])
        data = io.BytesIO()
        qrcode.make(base()+"/#pair="+code, box_size=7, border=4).convert("RGB").save(data, format="PNG")
        return Response(data.getvalue(), media_type="image/png")

    def personal_pair(page, challenge, body, request):
        if (body.agreement or body.context is not None) and body.context != page.context:
            raise HTTPException(409, "Your family or login changed. Refresh to continue.")
        if body.agreement or body.version is not None:
            family.check_version(body.version)
        if family.agreed(page.db, page.actor):
            family_tv.authorize_pair(page, challenge["secret"])
        elif body.agreement=="phone":
            family.accept(page.db, page.actor, body.version)
            family_tv.dismiss(page)
            family_tv.authorize_pair(page, challenge["secret"])
        elif not challenge["capability"] and not body.agreement and body.terms == sharing.TERMS:
            # 1.0.1 and the old pairing form confer no family permission.
            authorize(page.users, challenge["secret"], page.home, "personal")
        else:
            remote = family_tv.remote_allowed(page, challenge)
            if body.agreement=="tv" and remote:
                return family_tv.issue(page, challenge=challenge)
            # An already open 4.0 tab can only display string instructions.
            # Its original 1.0.1 completion above never grants family permission.
            if (request.headers.get("X-Frame") == "portal" and "authorization" not in request.headers
                    and request.headers.get("X-Framelee-Pair") != "family"):
                raise HTTPException(428, "Refresh this dashboard to review the family sharing rules and connect your TV.")
            raise HTTPException(428, dict(context=page.context,version=family.VERSION,
                                         rules=family.RULES,remote=remote))
        return {"ok":True}

    @app.post("/pair/approve")
    def approve(body: Approval, request: Request):
        channel = amazon(request)
        if not body.name.strip():
            raise HTTPException(400, "Name this TV")
        with registry() as users:
            users.execute("BEGIN IMMEDIATE")
            user = identify(users, request)
            home = family_id(user)
            with closing(gallery_for(home).connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = users.execute("""SELECT c.secret,c.expires,s.secret AS store,p.capability FROM challenges c
                    LEFT JOIN store_challenges s USING(secret) LEFT JOIN family_pairs p USING(secret)
                    WHERE c.code=? AND c.home IS NULL AND c.expires>? AND s.reviewer IS NULL""",
                    (body.code,time.time())).fetchone()
                if not row:
                    raise HTTPException(409, "Code expired or already used. Check the TV for a new code.")
                if channel and not row["store"]:
                    raise HTTPException(403)
                mode = business.check_view(db, request)
                if body.mode and body.mode != mode:
                    raise HTTPException(409, "Frame mode changed. Refresh and check this TV before pairing.")
                users.execute("UPDATE challenges SET name=? WHERE secret=?", (body.name.strip(),row["secret"]))
                if row["store"] and mode=="personal":
                    return personal_pair(family.owner_page(users, db, home, user[0]), row, body, request)
                if body.agreement or body.context or body.version:
                    raise HTTPException(409, "Family sharing is unavailable for this screen.")
                if row["store"] and body.terms != sharing.TERMS:
                    raise HTTPException(428, "Read and accept the content rules to connect this Amazon screen.")
                authorize(users, row["secret"], home, mode)
        return {"ok": True}

    @app.post("/pair/poll")
    def poll(request: Request):
        request.state.store = amazon(request)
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
            if not store and request.state.store:
                raise HTTPException(403)
            request.state.store = bool(store)
            home = row["home"]
            if not home:
                if store and row["code"] is None:
                    try:
                        return family_tv.pending(db, gallery_for, key)
                    except HTTPException as error:
                        if error.status_code == 410:
                            # Persist the terminal result even if the frame later resumes.
                            family_tv.revoke(db, row)
                            db.commit()
                        raise
                return store_review.exchange(db, key, digest) or {"pending": True}
            token = secrets.token_urlsafe(36)
            number = reserved if home == "original" else db.execute(
                "SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]
            device = secrets.token_hex(12)
            db.execute("INSERT INTO devices VALUES(?,?,?,?,?)",
                       (device,home,row["name"],digest(token),int(time.time())))
            if store:
                terms = family_tv.paired_terms(db, gallery_for, home, key) or sharing.TERMS
                db.execute("INSERT INTO store_devices VALUES(?,?)", (device,terms))
            approval = db.execute("SELECT mode FROM challenge_modes WHERE secret=?", (key,)).fetchone()
            if not approval:
                # A challenge approved before this upgrade has no recorded audience.
                # Ask for a new code rather than guessing who should see a gallery.
                raise HTTPException(410, "Check the new code on this TV.")
            displays.initialize(gallery_for(home), device, approval[0])
            db.execute("DELETE FROM challenges WHERE secret=?", (key,))
        if store:
            return dict(pending=False, token=token)
        return dict(pending=False, token=token, number=number)

    @app.delete("/devices/{device}")
    def forget(device: str, request: Request, home=household):
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            check_household(db, request, home)
            if not db.execute("DELETE FROM devices WHERE id=? AND home=?", (device,home)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.put("/style")
    def change(body: Preferences, request: Request, home=household):
        options = [body.layout, body.frame, body.surround, body.caption, body.duration]
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            check_household(db, request, home)
            db.execute("INSERT OR REPLACE INTO styles VALUES(?,?,?)",
                       (home,secrets.token_hex(12),json.dumps(options)))
        return {"ok": True}
