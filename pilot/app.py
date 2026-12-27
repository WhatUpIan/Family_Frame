"""Family Frame pilot. Single process, one registry and up to five isolated inboxes."""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

if __package__:
    from .media import Gallery, LOG
else:
    from media import Gallery, LOG

HERE = Path(__file__).resolve().parent
MAX_HOMES = 5
PHONE = r"^\+1[2-9][0-9]{9}$"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    number: str = Field(pattern=PHONE)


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
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if domain and not re.fullmatch(r"[a-zA-Z0-9.-]+", domain):
        raise RuntimeError("Invalid Railway domain")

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
        galleries = {row["id"]: Gallery(root / row["id"]) for row in db.execute("SELECT id FROM homes")}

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
        return FileResponse(HERE / "index.html")

    @app.get("/ui.js")
    def script():
        return FileResponse(HERE / "ui.js", media_type="text/javascript")

    @app.get("/style.css")
    def style():
        return FileResponse(HERE / "style.css")

    @app.get("/health")
    def health():
        return {"ok": True, "edition": "pilot-v2"}

    def identity(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401)
        value = auth[7:]
        if secrets.compare_digest(value.encode(), admin):
            return "admin", None
        hashed = digest(value)
        with registry() as db:
            row = db.execute("SELECT id,owner FROM homes WHERE owner=? OR tv=?", (hashed, hashed)).fetchone()
        if not row:
            raise HTTPException(401)
        return ("owner" if hashed == row["owner"] else "tv"), row["id"]

    def require(*roles):
        def check(user=Depends(identity)):
            if user[0] not in roles:
                raise HTTPException(403)
            return user[1]
        return Depends(check)

    owner = require("owner")
    operator = require("admin")
    reader = require("owner", "tv")

    @app.get("/account")
    def account(user=Depends(identity)):
        role, home = user
        with registry() as db:
            if role == "admin":
                rows = db.execute("""SELECT id,name,number,tv IS NOT NULL AS issued,
                                  (SELECT count(*) FROM senders WHERE home=homes.id) AS approved
                                  FROM homes ORDER BY rowid""")
                homes = [dict(r) for r in rows]
                if original:
                    homes.insert(0, dict(id="original", name="My family", number=reserved,
                                         issued=True, approved=len(original.config["family"])))
                return {"role": role, "homes": homes, "limit": MAX_HOMES, "original": bool(original)}
            if role != "owner":
                raise HTTPException(403)
            row = db.execute("SELECT name,number,tv IS NOT NULL AS issued FROM homes WHERE id=?", (home,)).fetchone()
            senders = db.execute("SELECT name,number FROM senders WHERE home=? ORDER BY name", (home,))
            return {"role": role, **dict(row), "senders": [dict(r) for r in senders]}

    @app.post("/homes")
    def enroll(contact: Contact, _=operator):
        if not contact.name.strip():
            raise HTTPException(400, "Enter a household name")
        if contact.number == reserved:
            raise HTTPException(409, "This number is reserved for the original family")
        home, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM homes").fetchone()[0] >= MAX_HOMES - int(bool(original)):
                raise HTTPException(409, "All five households are enrolled")
            try:
                db.execute("INSERT INTO homes VALUES(?,?,?,?,NULL)",
                           (home, contact.name.strip(), contact.number, digest(token)))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "This number already belongs to a household")
            (root / home).mkdir(mode=0o700)
            galleries[home] = Gallery(root / home)
        return {"code": token}

    @app.post("/homes/{home}/reset")
    def reset(home: str, _=operator):
        token = secrets.token_urlsafe(32)
        with registry() as db:
            if not db.execute("UPDATE homes SET owner=?, tv=NULL WHERE id=?", (digest(token), home)).rowcount:
                raise HTTPException(404)
        return {"code": token}

    @app.put("/senders")
    def approve(contact: Contact, home=owner):
        if not contact.name.strip():
            raise HTTPException(400, "Enter a name")
        with registry() as db:
            db.execute("INSERT OR REPLACE INTO senders VALUES(?,?,?)", (home, contact.number, contact.name.strip()))
        return {"ok": True}

    @app.post("/senders/remove")
    def remove(contact: Contact, home=owner):
        with registry() as db:
            db.execute("DELETE FROM senders WHERE home=? AND number=?", (home, contact.number))
        return {"ok": True}

    if original:
        @app.get("/archive")
        def archive(_=operator):
            with closing(original.connect()) as db:
                rows = db.execute("SELECT id,sender,caption FROM photos ORDER BY rowid DESC")
                return {"photos": [dict(id=k, sender=n, caption=c) for k,n,c in rows]}

        @app.get("/archive/{photo}")
        def archived_image(photo: str, _=operator):
            with closing(original.connect()) as db:
                row = db.execute("SELECT jpeg FROM photos WHERE id=?", (photo,)).fetchone()
                if not row:
                    raise HTTPException(404)
                return Response(row[0], media_type="image/jpeg")

    @app.get("/feed")
    def feed(home=reader):
        with closing(galleries[home].connect()) as db:
            rows = db.execute("SELECT id,sender,caption FROM photos ORDER BY rowid DESC")
            return {"photos": [dict(id=k, sender=n, caption=c) for k,n,c in rows]}

    @app.get("/image/{photo}")
    def image(photo: str, home=reader):
        with closing(galleries[home].connect()) as db:
            row = db.execute("SELECT jpeg FROM photos WHERE id=?", (photo,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg")

    @app.delete("/image/{photo}")
    def delete(photo: str, home=owner):
        with closing(galleries[home].connect()) as db, db:
            if not db.execute("DELETE FROM photos WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @app.delete("/roku")
    def revoke(home=owner):
        with registry() as db:
            db.execute("UPDATE homes SET tv=NULL WHERE id=?", (home,))
        return {"ok": True}

    @app.post("/roku")
    def package(home=owner):
        if not domain:
            raise HTTPException(409, "Generate a pilot Railway domain first")
        token = secrets.token_urlsafe(36)
        out = io.BytesIO()
        with registry() as db:
            number = db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]
            with ZipFile(out, "w", ZIP_DEFLATED) as z:
                for path in (HERE / "roku").rglob("*"):
                    if path.is_file() and (path.name == "manifest" or path.suffix in (".png", ".brs", ".xml")):
                        z.write(path, path.relative_to(HERE / "roku").as_posix())
                z.writestr("config.json", json.dumps(dict(number=number, url="https://" + domain + prefix, token=token)))
            db.execute("UPDATE homes SET tv=? WHERE id=?", (digest(token), home))
        return Response(out.getvalue(), media_type="application/zip",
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
            if event["event_type"] != "message.received":
                return
            p = event["payload"]
            if len(p["to"]) != 1:
                return
            to, sender = p["to"][0]["phone_number"], p["from"]["phone_number"]
            if not all(isinstance(x, str) for x in (to, sender, p["id"])):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise HTTPException(400)
        if to == reserved:
            return
        with registry() as db:
            row = db.execute("""SELECT h.id,s.name FROM homes h JOIN senders s ON h.id=s.home
                                WHERE h.number=? AND s.number=?""", (to, sender)).fetchone()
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
