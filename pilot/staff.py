"""Revocable Business review logins, isolated from dashboard and TV credentials."""
import hashlib
import json
import re
import secrets
import threading
import time
import unicodedata
from collections import deque
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

if __package__:
    from . import accounts, business
else:
    import accounts, business


COOKIE = "ff_review"
INVITE_SECONDS = 24 * 3600
SHIFT_SECONDS = 8 * 3600
MAX_REVIEWERS = 20
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
EXPIRED = "That invitation expired or has already been used. Ask the owner for a new link."
SIGNED_OUT = "Please sign in to review guest photos."


def setup(db):
    # Keep authorizations in the same DB as decisions. Revoking a login or
    # switching mode cannot race an approval between two separate commits.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS reviewers(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, folded TEXT UNIQUE NOT NULL,
            username TEXT UNIQUE NOT NULL, invitation TEXT UNIQUE, expires INTEGER,
            salt BLOB, verifier BLOB);
        CREATE TABLE IF NOT EXISTS review_sessions(
            token TEXT PRIMARY KEY, reviewer TEXT UNIQUE NOT NULL,
            context TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TRIGGER IF NOT EXISTS revoke_reviewer AFTER DELETE ON reviewers
            BEGIN DELETE FROM review_sessions WHERE reviewer=OLD.id; END;
        CREATE TRIGGER IF NOT EXISTS pause_reviewers AFTER UPDATE OF mode ON display_settings
            WHEN NEW.mode='personal'
            BEGIN DELETE FROM review_sessions; END;
    """)


def revoke_all(gallery):
    """The owning household's access was reset."""
    with closing(gallery.connect()) as db, db:
        db.execute("DELETE FROM reviewers")


def now():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def public_record(row):
    key, name, username, expires = row
    state = "active" if expires is None else "invited" if expires > now() else "expired"
    return dict(id=key, name=name, username=username, expires=expires, state=state)


class NewReviewer(BaseModel, extra="forbid"):
    name: str = Field(max_length=40)


def mount(app, household, gallery_for, galleries, base, prefix):
    cookie_path = prefix + "/staff/"
    attempts, guard = deque(), threading.Lock()
    creating = threading.Lock()
    hashing = threading.BoundedSemaphore(1)

    def find(sql, value):
        # A pilot has at most five frames. Use indexed lookups without giving a
        # browser its household ID or trusting one supplied by a reviewer.
        for gallery in galleries():
            with closing(gallery.connect()) as db:
                row = db.execute(sql, (value,)).fetchone()
                if row:
                    return gallery, row
        return None, None

    @app.get("/staff/")
    def staff_page():
        return FileResponse(Path(__file__).with_name("staff.html"), media_type="text/html")

    @app.get("/business/reviewers")
    def reviewers(home=household):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            business.require_business(db)
            return {"reviewers": [public_record(row) for row in db.execute(
                "SELECT id,name,username,expires FROM reviewers ORDER BY rowid")]}

    @app.post("/business/reviewers")
    def invite(body: NewReviewer, home=household):
        name = " ".join(unicodedata.normalize("NFKC", body.name).split())
        if not name or len(name) > 40 or any(unicodedata.category(c) in ("Cc", "Cf") for c in name):
            raise HTTPException(400, "Enter a reviewer name of up to 40 characters.")
        stem = re.sub("[^a-z0-9]+", "-", name.casefold())[:14].strip("-") or "reviewer"
        key, raw = secrets.token_hex(16), secrets.token_urlsafe(32)
        expires = now() + INVITE_SECONDS
        # Serialize allocation across the single worker, with no nested DB locks.
        with creating:
            username = stem + "-" + secrets.token_hex(5)
            while find("SELECT 1 FROM reviewers WHERE username=?", username)[1]:
                username = stem + "-" + secrets.token_hex(5)
            with closing(gallery_for(home).connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                business.require_business(db)
                if db.execute("SELECT 1 FROM reviewers WHERE folded=?", (name.casefold(),)).fetchone():
                    raise HTTPException(409, "Use a distinct name or revoke the previous invitation.")
                if db.execute("SELECT count(*) FROM reviewers").fetchone()[0] >= MAX_REVIEWERS:
                    raise HTTPException(409, "Revoke an unused reviewer login before inviting another.")
                db.execute("""INSERT INTO reviewers(id,name,folded,username,invitation,expires)
                              VALUES(?,?,?,?,?,?)""",
                           (key, name, name.casefold(), username, digest(raw), expires))
        return dict(reviewer=public_record((key, name, username, expires)),
                    link=(base or prefix) + "/staff/#invite=" + raw)

    @app.delete("/business/reviewers/{key}")
    def revoke(key: str, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            business.require_business(db)
            if not db.execute("DELETE FROM reviewers WHERE id=?", (key,)).rowcount:
                raise HTTPException(404)
        return {"ok": True}

    def check_client(request):
        if request.headers.get("x-frame") != "review" or "authorization" in request.headers:
            raise HTTPException(403)
        if request.cookies.get("ff24"):
            raise HTTPException(409, "A dashboard login is present. Sign out there first or use a private window.")

    async def credentials(request: Request):
        check_client(request)
        with guard:
            stamp = time.monotonic()
            while attempts and attempts[0] <= stamp - 60:
                attempts.popleft()
            if len(attempts) >= 18:
                raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
            attempts.append(stamp)
        # Avoid reflecting passwords or invitation secrets in validation errors.
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413)
            raw.extend(chunk)
        try:
            data = json.loads(raw.decode())
            password = data.get("password") if isinstance(data, dict) else None
            if not isinstance(password, str) or len(password) > 256:
                raise ValueError
            password.encode()
        except (ValueError, RecursionError):
            raise HTTPException(400, "Check your sign-in details.")
        return data

    def issue(db, response, key, name, username):
        raw, context = secrets.token_urlsafe(32), secrets.token_hex(16)
        db.execute("DELETE FROM review_sessions WHERE expires<=? OR reviewer=?", (now(), key))
        db.execute("INSERT INTO review_sessions VALUES(?,?,?,?)",
                   (digest(raw), key, context, now() + SHIFT_SECONDS))
        response.set_cookie(COOKIE, raw, httponly=True, secure=True, samesite="strict", path=cookie_path)
        return dict(name=name, username=username, context=context)

    @app.post("/staff/activate")
    def activate(response: Response, data=Depends(credentials)):
        secret = data.get("invitation")
        if not isinstance(secret, str) or not TOKEN.fullmatch(secret):
            raise HTTPException(409, EXPIRED)
        if len(data["password"].strip()) < 12:
            raise HTTPException(400, "Choose a password with at least 12 characters.")
        token = digest(secret)
        gallery, row = find("SELECT expires FROM reviewers WHERE invitation=?", token)
        if not row or row[0] <= now():
            raise HTTPException(409, EXPIRED)
        salt = secrets.token_bytes(16)
        with hashing:
            verifier = accounts.verifier(data["password"], salt)
        with closing(gallery.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            person = db.execute("""SELECT id,name,username FROM reviewers
                                   WHERE invitation=? AND expires>?""", (token, now())).fetchone()
            if not person or not business.enabled(db):
                raise HTTPException(409, EXPIRED)
            db.execute("""UPDATE reviewers SET invitation=NULL,expires=NULL,salt=?,verifier=?
                          WHERE id=?""", (salt, verifier, person[0]))
            return issue(db, response, *person)

    @app.post("/staff/login")
    def login(response: Response, data=Depends(credentials)):
        username = data.get("username")
        if not isinstance(username, str) or not username.isascii() or len(username) > 64:
            raise HTTPException(401, SIGNED_OUT)
        username = username.strip().lower()
        gallery, row = find("SELECT salt,verifier FROM reviewers WHERE username=? AND verifier IS NOT NULL",
                            username)
        with hashing:
            computed = accounts.verifier(data["password"], row[0] if row else bytes(16))
        if not row or not secrets.compare_digest(computed, row[1]):
            raise HTTPException(401, SIGNED_OUT)
        with closing(gallery.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            person = db.execute("SELECT id,name,username FROM reviewers WHERE username=? AND verifier=?",
                                (username, computed)).fetchone()
            if not person or not business.enabled(db):
                raise HTTPException(401, SIGNED_OUT)
            return issue(db, response, *person)

    @contextmanager
    def session(request, *, write=False, bootstrap=False):
        check_client(request)
        raw = request.cookies.get(COOKIE, "")
        if not TOKEN.fullmatch(raw):
            raise HTTPException(401, SIGNED_OUT)
        token = digest(raw)
        gallery, _ = find("SELECT 1 FROM review_sessions WHERE token=?", token)
        if not gallery:
            raise HTTPException(401, SIGNED_OUT)
        with closing(gallery.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            person = db.execute("""SELECT r.name,r.username,s.context FROM review_sessions s
                                   JOIN reviewers r ON r.id=s.reviewer
                                   WHERE s.token=? AND s.expires>?""", (token, now())).fetchone()
            if not person or not business.enabled(db):
                raise HTTPException(401, SIGNED_OUT)
            if not bootstrap and request.headers.get("x-review-context") != person[2]:
                raise HTTPException(412, "Your reviewer login changed. Reload to continue.")
            yield db, person

    @app.get("/staff/session")
    def profile(request: Request):
        with session(request, bootstrap=True) as (_, person):
            return dict(name=person[0], username=person[1], context=person[2])

    @app.post("/staff/logout")
    def logout(request: Request, response: Response):
        with session(request, write=True) as (db, _):
            db.execute("DELETE FROM review_sessions WHERE token=?", (digest(request.cookies[COOKIE]),))
        response.delete_cookie(COOKIE, path=cookie_path, secure=True, httponly=True, samesite="strict")
        return {"ok": True}

    @app.get("/staff/review")
    def queue(request: Request):
        with session(request) as (db, _):
            return {"pending": business.pending_guests(db)}

    @app.get("/staff/review/{key}")
    def photo(request: Request, key: str):
        with session(request) as (db, _):
            return business.pending_jpeg(db, key)

    @app.post("/staff/review/{key}")
    def approve(request: Request, key: str, body: business.Approval):
        with session(request, write=True) as (db, _):
            business.approve_guest(db, key, body.caption, business.sharing.accepted(request))
        return {"ok": True}

    @app.delete("/staff/review/{key}")
    def reject(request: Request, key: str):
        with session(request, write=True) as (db, _):
            business.reject_guest(db, key)
        return {"ok": True}
