"""Family Frame pilot. Single process, one registry and up to five isolated inboxes."""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

if __package__:
    from .media import Gallery, LOG
    from . import slides, pairing, accounts, inventory, invites, business, links
else:
    from media import Gallery, LOG
    import slides, pairing, accounts, inventory, invites, business, links

HERE = Path(__file__).resolve().parent
MAX_HOMES = 5
PHONE = r"^\+1[2-9][0-9]{9}$"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    number: str = Field(pattern=PHONE)


class Spare(BaseModel):
    number: str = Field(pattern=PHONE)


class Enrollment(BaseModel):
    mode: business.Mode = "personal"
    invite: invites.Invitation | None = None
    name: str = Field(min_length=1,max_length=32)
    number: str | None = Field(default=None,pattern=PHONE)
    source: str = Field(default="manual",pattern="^(manual|pool|telnyx)$")


def build(original=None, storage=None, password=None):
    if original is not None:
        root = storage
        admin = password
        key = original.key
        prefix = "/manage"
    else:
        if any(k in os.environ for k in ("FRAME_DIR", "FRAME_PASSWORD", "TELNYX_NUMBER", "FAMILY")):
            raise RuntimeError("Use the repository root for an existing household")
        root = Path(os.environ["PILOT_DIR"]).resolve()
        if not root.is_dir() or root == Path("/data") or (root / "family.sqlite").exists():
            raise RuntimeError("Mount a dedicated test directory")
        admin = os.environ["PILOT_ADMIN"].strip().encode()
        if len(admin) < 32 or not admin.isascii():
            raise RuntimeError("Set a random 32+ character pilot admin credential")
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(os.environ["PILOT_PUBLIC_KEY"].strip(), validate=True))
        prefix = ""
    reserved = original.config["number"] if original else None
    # The Telnyx webhook stays on its existing Railway address.
    webhook_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    origin = links.public_origin(webhook_domain, integrated=original is not None)
    if webhook_domain and not origin:
        raise RuntimeError("Invalid Railway domain")
    base = origin + prefix if origin else ""

    @contextmanager
    def registry():
        with closing(sqlite3.connect(root / "pilot.sqlite", timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    with registry() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS homes(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, number TEXT UNIQUE NOT NULL,
            owner TEXT UNIQUE NOT NULL, tv TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS senders(
            home TEXT REFERENCES homes(id), number TEXT, name TEXT NOT NULL,
            PRIMARY KEY(home,number));
        """)
        pairing.setup(db)
        accounts.setup(db, admin)
        invites.setup(db)
        if original:
            family = original.config["family"]
            for number, name in db.execute("SELECT number,name FROM overrides"):
                if name:
                    family[number] = name
                else:
                    family.pop(number, None)
        galleries = {row["id"]: Gallery(root / row["id"]) for row in db.execute("SELECT id FROM homes")}

    def gallery_for(home):
        return original if home == "original" else galleries[home]

    def stats(home):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            table = business.library(db)
            count, size = db.execute(f"SELECT count(*),coalesce(sum(length(jpeg)),0) FROM {table}").fetchone()
            if table == "business_photos":
                queued = db.execute("SELECT count(*) FROM guest_jobs").fetchone()[0]
                pending = db.execute("SELECT count(*) FROM review_queue").fetchone()[0]
                return dict(mode="business", photos=count, size=size, queued=queued, pending=pending)
            queued = db.execute("SELECT count(*) FROM inbox WHERE url IS NOT NULL").fetchone()[0]
        return dict(mode="personal", photos=count, size=size, queued=queued, pending=0)

    def work(stop):
        while not stop.is_set():
            active = False
            for gallery in list(galleries.values()):
                try:
                    active |= gallery.process()
                except Exception:
                    LOG.error("Could not process pilot inbox. Check storage.")
            if not active:
                stop.wait(1)

    @asynccontextmanager
    async def lifespan(app):
        stop = threading.Event()
        thread = threading.Thread(target=work, args=(stop,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(2)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def privacy(request: Request, call_next):
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        })
        return response

    @app.get("/")
    def index():
        return links.page(HERE / "index.html", origin, prefix)

    @app.get("/ui.js")
    def script():
        return FileResponse(HERE / "ui.js", media_type="text/javascript")

    @app.get("/studio.js")
    def studio_script():
        return FileResponse(HERE / "studio.js", media_type="text/javascript")

    @app.get("/style.css")
    def style():
        return FileResponse(HERE / "style.css")

    app.mount("/brand", StaticFiles(directory=HERE / "brand"), name="brand")

    @app.get("/health")
    def health():
        return {"ok": True, "edition": business.EDITION,
                "snapshot_complete": bool(original and (root.parent / "before-2.5" / "complete").is_file())}

    def resolve(value, db):
        if secrets.compare_digest(value.encode(), admin):
            return "admin", None
        hashed = digest(value)
        if original and db.execute("SELECT 1 FROM original_owner WHERE owner=?", (hashed,)).fetchone():
            return "owner", "original"
        device = db.execute("SELECT home FROM devices WHERE token=?", (hashed,)).fetchone()
        if device:
            return "tv", device[0]
        row = db.execute("SELECT id,owner FROM homes WHERE owner=? OR tv=?", (hashed,hashed)).fetchone()
        if not row:
            raise HTTPException(401)
        return ("owner" if hashed == row["owner"] else "tv"), row["id"]

    def identity(request: Request):
        auth = request.headers.get("authorization","")
        with registry() as db:
            if auth.startswith("Bearer "):
                return resolve(auth[7:],db)
            if request.headers.get("x-frame")=="portal" and request.cookies.get("ff24"):
                return accounts.session(db,request,digest)
        raise HTTPException(401)

    accounts.mount(app,registry,identity,resolve,digest,prefix)

    def require(*roles):
        def check(user=Depends(identity)):
            if user[0] not in roles:
                raise HTTPException(403)
            return user[1]
        return Depends(check)

    def family_id(user=Depends(identity)):
        if user[0] == "admin" and original:
            return "original"
        if user[0] != "owner":
            raise HTTPException(403)
        return user[1]

    household = Depends(family_id)
    business.mount(app, household, gallery_for)
    pairing.mount(app, registry, household, base, reserved, digest, slides)
    owner = require("owner")
    operator = require("admin")
    reader = require("owner", "tv")

    @app.get("/account")
    def account(mine: bool=False, user=Depends(identity)):
        role, home = user
        with registry() as db:
            if role == "admin" and mine and original:
                role, home = "owner", "original"
            if role == "admin":
                rows = db.execute("""SELECT id,name,number,tv IS NOT NULL AS issued,
                                  (SELECT count(*) FROM senders WHERE home=homes.id) AS approved
                                  FROM homes ORDER BY rowid""")
                homes = [dict(r) for r in rows]
                if original:
                    homes.insert(0, dict(id="original", name="My family", number=reserved,
                                         issued=True, approved=len(original.config["family"])))
                for entry in homes:
                    if entry["id"] != "original":
                        entry["invitation"] = invites.status(db, entry["id"])
                    entry.update(stats(entry["id"]))
                    entry["paired"] = len(pairing.devices(db, entry["id"]))
                return {"role": role, "homes": homes, "limit": MAX_HOMES, "original": bool(original),
                        "spares":inventory.available(db,reserved),"telnyx":inventory.configured(),
                        "sms":invites.enabled() and inventory.configured()}
            if role != "owner":
                raise HTTPException(403)
            extra = dict(devices=pairing.devices(db, home), style=pairing.style(db, home), **stats(home))
            if home == "original":
                return dict(role=role,name="My family",number=reserved,protected=True,
                            senders=[dict(number=n,name=v) for n,v in sorted(family.items())], **extra)
            row = db.execute("SELECT name,number,tv IS NOT NULL AS issued FROM homes WHERE id=?", (home,)).fetchone()
            senders = db.execute("SELECT name,number FROM senders WHERE home=? ORDER BY name", (home,))
            return {"role": role, **dict(row), **extra, "senders": [dict(r) for r in senders]}

    @app.post("/inventory/check")
    def check_inventory(_=operator):
        candidates = inventory.discover(webhook_domain)
        with registry() as db:
            return {"eligible":len(candidates),"available":len(inventory.available(db,reserved,candidates))}

    @app.put("/inventory")
    def reserve(body: Spare, _=operator):
        number = body.number
        if not re.fullmatch(PHONE,number):
            raise HTTPException(400,"Use a US number with +1.")
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if not inventory.available(db,reserved,[number]):
                raise HTTPException(409,"This number is already assigned.")
            db.execute("INSERT OR IGNORE INTO spare_numbers VALUES(?)",(number,))
        return {"ok":True}

    @app.delete("/inventory")
    def unreserve(body: Spare, _=operator):
        number = body.number
        with registry() as db:
            db.execute("DELETE FROM spare_numbers WHERE number=?",(number,))
        return {"ok":True}

    def verified_numbers(body):
        if body and body.method=="telnyx":
            if not invites.enabled() or not body.consent:
                raise HTTPException(409,"Enable Telnyx invitations and confirm consent first.")
            return inventory.discover(webhook_domain)
        return None

    @app.post("/homes/{home}/invite")
    def reinvite(home: str, body: invites.Invitation, _=operator):
        verified = verified_numbers(body)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()
            if not row:
                raise HTTPException(404)
            with closing(gallery_for(home).connect()) as files:
                personal = not business.enabled(files)
            result = invites.prepare(db,home,row[0],body,base,reserved,digest,verified,personal)
        return invites.deliver(registry,result,body,digest)

    @app.post("/homes")
    def enroll(contact: Enrollment, _=operator):
        if not contact.name.strip():
            raise HTTPException(400,"Enter a household name")
        verified = verified_numbers(contact.invite)
        candidates = None
        if contact.source == "telnyx":
            if not inventory.configured():
                raise HTTPException(409,"Connect Telnyx or add spare numbers first.")
            candidates = verified if verified is not None else inventory.discover(webhook_domain)
        if contact.source == "manual" and (not contact.number or contact.number == reserved):
            raise HTTPException(409,"Enter a dedicated, unassigned number.")
        home, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM homes").fetchone()[0] >= MAX_HOMES - int(bool(original)):
                raise HTTPException(409, "All five households are enrolled")
            number = contact.number
            if contact.source != "manual":
                free = inventory.available(db,reserved,candidates)
                if not free:
                    raise HTTPException(409,"No unused MMS numbers available. Add a spare first.")
                number = free[0]
            db.execute("DELETE FROM spare_numbers WHERE number=?", (number,))
            try:
                db.execute("INSERT INTO homes VALUES(?,?,?,?,NULL)",
                           (home, contact.name.strip(), number, digest(token)))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "This number already belongs to a household")
            if contact.invite:
                result = invites.prepare(db,home,number,contact.invite,base,reserved,digest,verified,
                                         contact.mode == "personal")
            (root / home).mkdir(mode=0o700)
            gallery = Gallery(root / home)
            if contact.mode == "business":
                with closing(gallery.connect()) as files, files:
                    business.set_mode(files, contact.mode)
            galleries[home] = gallery
        if contact.invite:
            return invites.deliver(registry,result,contact.invite,digest)
        return {"code": token,"number":number}

    @app.post("/homes/{home}/reset")
    def reset(home: str, _=operator):
        token = secrets.token_urlsafe(32)
        with registry() as db:
            if not db.execute("UPDATE homes SET owner=?, tv=NULL WHERE id=?", (digest(token), home)).rowcount:
                raise HTTPException(404)
            db.execute("DELETE FROM invitations WHERE home=?", (home,))
            accounts.forget(db,home)
            pairing.disconnect(db, home)
        return {"code": token}

    if original:
        @app.post("/family-code")
        def family_code(_=operator):
            token = secrets.token_urlsafe(32)
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                accounts.forget(db,"original")
                db.execute("INSERT OR REPLACE INTO original_owner VALUES(1,?)", (digest(token),))
            return {"code": token}

    @app.put("/senders")
    def approve(contact: Contact, home=household):
        if not contact.name.strip():
            raise HTTPException(400, "Enter a name")
        with registry() as db:
            if home == "original":
                db.execute("INSERT OR REPLACE INTO overrides VALUES(?,?)", (contact.number,contact.name.strip()))
                db.commit()
                family[contact.number] = contact.name.strip()
                return {"ok": True}
            db.execute("INSERT OR REPLACE INTO senders VALUES(?,?,?)", (home, contact.number, contact.name.strip()))
        return {"ok": True}

    @app.post("/senders/remove")
    def remove(contact: Contact, home=household):
        with registry() as db:
            if home == "original":
                db.execute("INSERT OR REPLACE INTO overrides VALUES(?,NULL)", (contact.number,))
                db.commit()
                family.pop(contact.number,None)
                return {"ok": True}
            db.execute("DELETE FROM senders WHERE home=? AND number=?", (home, contact.number))
        return {"ok": True}

    def collection(home):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            rows = db.execute(f"SELECT id,sender,caption FROM {business.library(db)} ORDER BY rowid DESC")
            return {"photos": [dict(id=k, sender=n, caption=c) for k,n,c in rows]}

    def original_image(home, key):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            row = db.execute(f"SELECT jpeg FROM {business.library(db)} WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg")

    if original:
        @app.get("/archive")
        def archive(_=operator):
            return collection("original")

        @app.get("/archive/{photo}")
        def archived_image(photo: str, _=operator):
            return original_image("original", photo)

    @app.get("/slides")
    def frames(pair: bool = False, home=reader):
        result = slides.listing(gallery_for(home), pair)
        with registry() as db:
            result["style"] = pairing.style(db,home)
        return result

    @app.get("/slide/{photo}")
    def view(photo: str, layout: str="smart", frame: str="none", bg: str="blur", home=reader):
        return slides.slide(gallery_for(home), photo, layout, frame, bg)

    @app.get("/feed")
    def feed(home=reader, user=Depends(identity)):
        if user[0] == "tv":
            return slides.listing(gallery_for(home), False, full_personal=True)
        return collection(home)

    @app.get("/image/{photo}")
    def image(photo: str, home=reader, user=Depends(identity)):
        if user[0] == "tv":
            return slides.tv_image(gallery_for(home), photo)
        return original_image(home, photo)

    def tables(db):
        return ("business_photos", "business_removed") if business.enabled(db) else ("photos", "removed")

    @app.delete("/image/{photo}")
    def delete(photo: str, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            photos, trash = tables(db)
            db.execute(f"CREATE TABLE IF NOT EXISTS {trash}(id TEXT PRIMARY KEY,sender TEXT,caption TEXT,jpeg BLOB)")
            if not db.execute(f"INSERT INTO {trash} SELECT * FROM {photos} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
            db.execute(f"DELETE FROM {photos} WHERE id=?", (photo,))
        return {"ok": True}

    @app.get("/removed")
    def removed(home=household):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            _, trash = tables(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (trash,)).fetchone():
                return []
            return [dict(id=k,sender=n,caption=c) for k,n,c in db.execute(
                f"SELECT id,sender,caption FROM {trash} ORDER BY rowid DESC")]

    @app.post("/restore/{photo}")
    def restore(photo: str, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            photos, trash = tables(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (trash,)).fetchone():
                raise HTTPException(404)
            if not db.execute(f"INSERT INTO {photos} SELECT * FROM {trash} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
            if not db.execute(f"DELETE FROM {trash} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.delete("/roku")
    def revoke(home=owner):
        with registry() as db:
            db.execute("UPDATE homes SET tv=NULL WHERE id=?", (home,))
        return {"ok": True}

    @app.post("/roku")
    def package(home=owner):
        if home == "original":
            raise HTTPException(403)
        if not base:
            raise HTTPException(409, "Generate a pilot Railway domain first")
        token = secrets.token_urlsafe(36)
        with registry() as db:
            number = db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]
            body = slides.package(dict(number=number, url=base, token=token))
            db.execute("UPDATE homes SET tv=? WHERE id=?", (digest(token), home))
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="FamilyFrame-Pilot.zip"'})

    def route(body, stamp, signature):
        try:
            if abs(time.time() - int(stamp)) > 300:
                raise ValueError
            key.verify(base64.b64decode(signature, validate=True), stamp.encode() + b"|" + body)
        except (ValueError, InvalidSignature):
            raise HTTPException(403)
        try:
            event = json.loads(body)["data"]
            if event["event_type"] in ("message.finalized","message.received"):
                with registry() as db:
                    invites.event(db,event["event_type"],event["payload"])
            if event["event_type"] != "message.received":
                return
            p = event["payload"]
            if len(p["to"]) != 1:
                return
            to, sender = p["to"][0]["phone_number"], p["from"]["phone_number"]
            if not all(isinstance(x, str) for x in (to, sender, p["id"])):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(400)
        if to == reserved:
            return
        with registry() as db:
            row = db.execute("""SELECT h.id,s.name FROM homes h LEFT JOIN senders s
                                ON h.id=s.home AND s.number=? WHERE h.number=?""", (sender, to)).fetchone()
        if row:
            galleries[row["id"]].queue(p, row["name"])

    app.state.route = route

    @app.post("/pilot/inbound", status_code=204)
    async def receive(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 256000:
                raise HTTPException(413)
        await run_in_threadpool(route, bytes(body), request.headers.get("telnyx-timestamp",""),
                                request.headers.get("telnyx-signature-ed25519",""))

    return app
