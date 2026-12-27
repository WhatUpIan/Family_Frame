"""Each pilot household gets an independent photo inbox."""
import io
import logging
import secrets
import sqlite3
import time
from contextlib import closing
from urllib.parse import urljoin
import re

import httpx
from fastapi import HTTPException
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
    def __init__(self, directory):
        self.db = directory / "photos.sqlite"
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

    def queue(self, p, sender):
        try:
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
            db.execute("DELETE FROM photos WHERE rowid NOT IN (SELECT rowid FROM photos ORDER BY rowid DESC LIMIT ?)", (KEEP,))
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
