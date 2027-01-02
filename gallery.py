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
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps

from pilot import business, library, displays
from pilot.invites import START_COMMANDS, STOP_COMMANDS
from pilot.media import setup_gallery

LOG = logging.getLogger("uvicorn.error")
LIMIT = 10 * 1024 * 1024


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
        self.approvals_loaded = False
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(config["public_key"], validate=True))
        if len(config["token"]) < 40 or not config["family"]:
            raise ValueError("Missing token or family")
        setup_gallery(self.db)

    def connect(self):
        # Match the account registry's bounded wait for a concurrent MMS commit.
        return sqlite3.connect(self.db.absolute().as_uri()+"?mode=rw", uri=True, timeout=5)

    def _can_receive_without_portal(self, payload):
        # Before the registry loads, even a configured sender may have been
        # removed. Consent changes and other destinations need that registry.
        targets = payload.get("to")
        if not self.approvals_loaded or not isinstance(targets, list) or len(targets) != 1:
            return False
        if not isinstance(targets[0], dict) or targets[0].get("phone_number") != self.config["number"]:
            return False
        command = " ".join((payload.get("text") or "").upper().split())
        return command not in STOP_COMMANDS and command not in START_COMMANDS

    def ingest(self, raw, timestamp, signature, *, portal_failed=False):
        try:
            if abs(time.time() - int(timestamp)) > 300:
                raise ValueError()
            self.key.verify(base64.b64decode(signature, validate=True), timestamp.encode() + b"|" + raw)
        except (ValueError, InvalidSignature):
            raise HTTPException(403)
        try:
            event = json.loads(raw)["data"]
            if portal_failed and event["event_type"] == "message.finalized":
                raise HTTPException(503)
            if event["event_type"] != "message.received":
                return
            p = event["payload"]
            if portal_failed and not self._can_receive_without_portal(p):
                raise HTTPException(503)
            sender = self.config["family"].get(p["from"]["phone_number"])
            if not isinstance(p["from"]["phone_number"],str) or not isinstance(p["id"],str):
                raise ValueError
            if not any(t["phone_number"] == self.config["number"] for t in p["to"]):
                return
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(400)
        return business.enqueue(self, p, sender)

    def save(self, jpeg, sender, caption, job=None, guest=False):
        business.complete(self, jpeg, sender, caption, job, guest)

    def process(self):
        row = business.next_job(self)
        if not row:
            return False
        job, url, sender, caption, attempts, guest = row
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
            business.retry(self, job, attempts, guest)
        else:
            self.save(jpeg, sender, caption, job, guest)
            LOG.info("Attachment %d processed", job)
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
    app.state.portal_failed = False

    @app.get("/health")
    def health(response: Response):
        if app.state.portal_failed:
            response.status_code = 503
            response.headers["Cache-Control"] = "no-store"
            return {"ok": False}
        return {"ok": True, "roku_version": slides.VERSION, "edition": business.EDITION}

    def dispatch(raw, stamp, signature, tasks):
        # Both routes can wait for SQLite. Keep them ordered on one worker
        # without holding up the ASGI event loop during a busy write.
        accepted = gallery.ingest(raw, stamp, signature, portal_failed=app.state.portal_failed)
        portal = getattr(app.state, "portal", None)
        if portal is not None:
            portal.state.route(raw, stamp, signature, tasks, accepted)

    @app.post("/telnyx", status_code=204)
    async def receive(request: Request, tasks: BackgroundTasks):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 256000:
                raise HTTPException(413)
            body.extend(chunk)
        stamp = request.headers.get("telnyx-timestamp", "")
        signature = request.headers.get("telnyx-signature-ed25519", "")
        await run_in_threadpool(dispatch, bytes(body), stamp, signature, tasks)

    from pilot import slides

    def check_tv(request):
        auth = request.headers.get("authorization", "").encode()
        if not secrets.compare_digest(auth, ("Bearer " + gallery.config["token"]).encode()):
            raise HTTPException(401)

    @app.get("/slides")
    def frames(request: Request, response: Response, pair: bool = False):
        check_tv(request)
        response.headers["Cache-Control"] = "private, no-store"
        displays.check_in(gallery,"legacy",request)
        result = slides.listing(gallery,pair,screen="legacy")
        with closing(gallery.connect()) as db:
            override = displays.style(db,"legacy")
            if override:
                result["style"] = override
        return result

    @app.get("/slide/{key}")
    def view(key: str, request: Request, layout: str="smart", frame: str="none", bg: str="blur"):
        check_tv(request)
        return slides.slide(gallery,key,layout,frame,bg,screen="legacy")

    @app.get("/feed")
    def feed(request: Request, response: Response):
        check_tv(request)
        response.headers["Cache-Control"] = "private, no-store"
        displays.check_in(gallery,"legacy",request)
        return slides.listing(gallery,False,screen="legacy")

    @app.get("/image/{key}")
    def image(key: str, request: Request):
        check_tv(request)
        return slides.tv_image(gallery,key,screen="legacy")

    return app
