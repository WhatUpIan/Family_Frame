"""Single-household photo inbox. Run one server process per data directory."""
import base64
import io
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from urllib.parse import urljoin
import re

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, HTTPException, Request, Response
from PIL import Image, ImageOps

LOG = logging.getLogger("uvicorn.error")
LIMIT = 10 * 1024 * 1024
KEEP = 100


class AttachmentError(ValueError):
    """Only fixed diagnostic strings, never message contents or signed URLs."""


def media_target(url):
    target = httpx.URL(url)
    host = target.raw_host.decode("ascii")
    if target.scheme != "https" or target.userinfo or target.port not in (None, 443):
        raise AttachmentError("unsafe media URL")
    # The webhook signature and sender are checked before queuing. Permit
    # provider storage endpoints, validating every redirect independently.
    if not (host.endswith((".telnyx.com", ".telnyx.net", ".telnyxstorage.com",
                           ".telnyxusercontent.com", ".cloudfront.net", ".storage.googleapis.com"))
            or host == "storage.googleapis.com"
            or re.fullmatch(r"(?:[a-z0-9.-]+[.])?s3(?:[.-][a-z0-9-]+)*[.]amazonaws[.]com", host)):
        raise AttachmentError("unrecognized media host")
    return target


def fetch(url):
    with httpx.Client(timeout=12, follow_redirects=False, headers={"Accept-Encoding":"identity"}) as client:
        for hop in range(4):
            target = media_target(url)
            with client.stream("GET", target) as res:
                if res.status_code in (301, 302, 303, 307, 308):
                    if not res.headers.get("location") or hop == 3:
                        raise AttachmentError("missing or excessive media redirects")
                    url = urljoin(str(target), res.headers["location"])
                    continue
                res.raise_for_status()
                data = bytearray()
                for chunk in res.iter_bytes(65536):
                    if len(data) + len(chunk) > LIMIT:
                        raise AttachmentError("image exceeds 10 MiB")
                    data.extend(chunk)
                return data


def normalize(raw):
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
        if img.width * img.height > 32000000:
            if img.format != "JPEG" or img.width * img.height > 52000000:
                raise AttachmentError("image dimensions too large")
            img.draft("RGB", (1920, 1920))
            if img.width * img.height > 32000000:
                raise AttachmentError("image dimensions too large")
        img.thumbnail((1920, 1920))
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((1920, 1080))
        buf = io.BytesIO()
        img.info.clear()
        img.save(buf, "JPEG", quality=88)
        return buf.getvalue()


class Gallery:
    def __init__(self, directory, config):
        self.db = Path(directory) / "family.sqlite"
        self.config = config
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(config["public_key"], validate=True))
        if len(config["token"]) < 40 or not config["family"]:
            raise ValueError("Missing token or family")
        with closing(self.connect()) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS inbox(
                message TEXT, part INTEGER, url TEXT, sender TEXT, caption TEXT,
                attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
                PRIMARY KEY(message,part));
              CREATE TABLE IF NOT EXISTS photos(
                id TEXT PRIMARY KEY, sender TEXT, caption TEXT, jpeg BLOB);
            """)

    def connect(self):
        return sqlite3.connect(self.db, timeout=2)

    def ingest(self, raw, timestamp, signature):
        try:
            if abs(time.time() - int(timestamp)) > 300:
                raise ValueError()
            self.key.verify(base64.b64decode(signature, validate=True), timestamp.encode() + b"|" + raw)
        except (ValueError, InvalidSignature):
            raise HTTPException(403)
        try:
            event = json.loads(raw)["data"]
            if event["event_type"] != "message.received":
                return
            p = event["payload"]
            sender = self.config["family"].get(p["from"]["phone_number"])
            if not sender or not any(t["phone_number"] == self.config["number"] for t in p["to"]):
                return
            caption = " ".join((p.get("text") or "").split())[:100]
            rows = [(p["id"], i, part["url"], sender, caption)
                    for i, part in enumerate((p.get("media") or [])[:10])
                    if (part.get("content_type") or "image/").startswith("image/")]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(400)
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR IGNORE INTO inbox(message,part,url,sender,caption) VALUES(?,?,?,?,?)", rows)

    def save(self, jpeg, sender, caption, job=None):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO photos VALUES(?,?,?,?)", (secrets.token_hex(24), sender, caption, jpeg))
            # Only limit the TV feed. Never prune the original household archive.
            if job is not None:
                self.finish(db, job)

    @staticmethod
    def finish(db, job):
        # Retain only the deduplication key after processing.
        db.execute("UPDATE inbox SET url=NULL, sender=NULL, caption=NULL WHERE rowid=?", (job,))

    def process(self):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT rowid,url,sender,caption,attempts FROM inbox
                WHERE url IS NOT NULL AND due<=? ORDER BY rowid LIMIT 1""", (time.time(),)).fetchone()
        if not row:
            return False
        job, url, sender, caption, attempts = row
        try:
            stage = "download"
            raw = fetch(url)
            stage = "image conversion"
            jpeg = normalize(raw)
        except Exception as exc:
            reason = type(exc).__name__
            if isinstance(exc, AttachmentError):
                reason = str(exc)
            elif isinstance(exc, httpx.HTTPStatusError):
                reason = "HTTP %d" % exc.response.status_code
            elif isinstance(exc, Image.UnidentifiedImageError):
                reason = "unsupported or unreadable image, try JPEG"
            LOG.warning("Attachment %d attempt %d failed during %s (%s)", job, attempts + 1, stage, reason)
            with closing(self.connect()) as db, db:
                if attempts >= 4:
                    self.finish(db, job)
                else:
                    db.execute("UPDATE inbox SET attempts=attempts+1,due=? WHERE rowid=?",
                               (time.time() + 5 * 3**attempts, job))
        else:
            self.save(jpeg, sender, caption, job)
            LOG.info("Attachment %d saved to gallery", job)
        return True

    def worker(self, stop):
        while not stop.is_set():
            try:
                if self.process():
                    continue
            except Exception:
                LOG.error("Inbox unavailable. Check disk space and permissions.")
            stop.wait(1)


def create_app(directory=None, config=None):
    root = Path(directory or os.getenv("FRAME_DIR", "private"))
    gallery = Gallery(root, config or json.loads((root / "settings.json").read_text()))
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(app):
        thread = threading.Thread(target=gallery.worker, args=(stop,), daemon=True)
        thread.start()
        portal = getattr(app.state, "portal", None)
        try:
            if portal is None:
                yield
            else:
                async with portal.router.lifespan_context(portal):
                    yield
        finally:
            stop.set()
            thread.join(2)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.gallery = gallery

    @app.get("/health")
    def health():
        return {"ok": True, "roku_version": slides.VERSION}

    @app.post("/telnyx", status_code=204)
    async def receive(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 256000:
                raise HTTPException(413)
        stamp = request.headers.get("telnyx-timestamp", "")
        signature = request.headers.get("telnyx-signature-ed25519", "")
        raw = bytes(body)
        gallery.ingest(raw, stamp, signature)
        portal = getattr(app.state, "portal", None)
        if portal is not None:
            portal.state.route(raw, stamp, signature)

    from pilot import slides

    def check_tv(request):
        auth = request.headers.get("authorization", "").encode()
        if not secrets.compare_digest(auth, ("Bearer " + gallery.config["token"]).encode()):
            raise HTTPException(401)

    @app.get("/slides")
    def frames(request: Request, response: Response, pair: bool = False):
        check_tv(request)
        response.headers["Cache-Control"] = "private, no-store"
        return slides.listing(gallery, pair)

    @app.get("/slide/{key}")
    def view(key: str, request: Request, layout: str="smart", frame: str="none", bg: str="blur"):
        check_tv(request)
        return slides.slide(gallery, key, layout, frame, bg)

    @app.get("/feed")
    def feed(request: Request, response: Response):
        auth = request.headers.get("authorization", "").encode()
        if not secrets.compare_digest(auth, ("Bearer " + gallery.config["token"]).encode()):
            raise HTTPException(401)
        response.headers["Cache-Control"] = "private, no-store"
        with closing(gallery.connect()) as db:
            return {"photos": [{"id": key, "sender": sender, "caption": caption}
                               for key, sender, caption in db.execute(
                                   "SELECT id,sender,caption FROM photos ORDER BY rowid DESC LIMIT ?", (KEEP,))]}

    @app.get("/image/{key}")
    def image(key: str, request: Request):
        if not secrets.compare_digest(request.headers.get("authorization", "").encode(),
                                      ("Bearer " + gallery.config["token"]).encode()):
            raise HTTPException(401)
        with closing(gallery.connect()) as db:
            row = db.execute("SELECT jpeg FROM photos WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404)
        return Response(row[0], media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

    return app
