"""Each pilot household gets an independent photo inbox."""
import io
import logging
import sqlite3
from contextlib import closing
from urllib.parse import urljoin
import re

import httpx
from PIL import Image, ImageOps

if __package__:
    from . import business, library, displays
else:
    import business, library, displays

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


def require_tables(db, expected):
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not expected.issubset(present):
        raise RuntimeError("An existing database is missing required tables. Check the storage volume.")


def setup_gallery(path, *, existing=False):
    # On the supported Python 3.12+ runtime use one transaction for all
    # additive schema work, instead of a disk sync per CREATE statement.
    options = {"autocommit":False} if hasattr(sqlite3,"LEGACY_TRANSACTION_CONTROL") else {}
    current = existing or path.exists()
    uri = path.absolute().as_uri() + ("?mode=rw" if current else "?mode=rwc")
    with closing(sqlite3.connect(uri, uri=True, timeout=5, **options)) as db, db:
        if current:
            require_tables(db, {"inbox","photos"})
        db.executescript("""
          CREATE TABLE IF NOT EXISTS inbox(
            message TEXT, part INTEGER, url TEXT, sender TEXT, caption TEXT,
            attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
            PRIMARY KEY(message,part));
          CREATE TABLE IF NOT EXISTS photos(
            id TEXT PRIMARY KEY, sender TEXT, caption TEXT, jpeg BLOB);
        """)
        business.setup(db)
        library.setup(db)
        displays.setup(db)


class Gallery:
    def __init__(self, directory, *, existing=False):
        self.db = directory / "photos.sqlite"
        setup_gallery(self.db, existing=existing)

    def connect(self):
        return sqlite3.connect(self.db.absolute().as_uri()+"?mode=rw", uri=True, timeout=5)

    def queue(self, p, sender):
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
