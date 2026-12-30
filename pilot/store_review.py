"""Appstore pairing. Review access is isolated from every household and SMS route."""
import argparse
import datetime
import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

LOGIN = "amazon-review"
SAMPLES = {
    "1"*48: ("family", "An afternoon together"),
    "2"*48: ("friends", "Good company"),
    "3"*48: ("frame", "A little moment from home"),
}
REVIEW = object()


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS review_access(
            login TEXT PRIMARY KEY, verifier TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS review_devices(
            digest TEXT PRIMARY KEY, login TEXT NOT NULL REFERENCES review_access(login) ON DELETE CASCADE,
            expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS store_challenges(
            secret TEXT PRIMARY KEY REFERENCES challenges(secret) ON DELETE CASCADE,
            reviewer TEXT REFERENCES review_access(login) ON DELETE RESTRICT);
        CREATE TABLE IF NOT EXISTS store_devices(
            device TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
            terms TEXT NOT NULL);
    """)


def provision(db, verifier, days):
    # Only a verifier for a random 256-bit access code travels to the service.
    if not re.fullmatch("[a-f0-9]{64}", verifier) or not 1 <= days <= 90:
        raise ValueError("Use a SHA-256 verifier and 1–90 days.")
    expires = int(time.time()) + days*86400
    if not db.execute("INSERT OR IGNORE INTO review_access VALUES(?,?,?)",
                      (LOGIN,verifier,expires)).rowcount:
        raise ValueError("Already provisioned. Revoke the previous access explicitly first.")
    return expires


def revoke(db):
    db.execute("DELETE FROM challenges WHERE secret IN (SELECT secret FROM store_challenges WHERE reviewer=?)",
               (LOGIN,))
    db.execute("DELETE FROM review_access WHERE login=?", (LOGIN,))


class Pairing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: str = Field(min_length=1, max_length=48)
    access: str = Field(min_length=1, max_length=96)
    code: str = Field(pattern=r"^[0-9]{8}$")
    agree: StrictBool


def mount(app, registry):
    # A single process serves this private, infrequently used form. Bound both
    # work and memory, even for invalid credentials. No client addresses stored.
    recent = deque()
    lock = threading.Lock()

    @app.post("/review/pair")
    def approve(body: Pairing, request: Request):
        if request.headers.get("X-Frame") != "website" or not body.agree:
            raise HTTPException(403)
        if request.headers.get("content-type","").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415)
        now = int(time.time())
        with lock:
            while recent and recent[0] <= now-60:
                recent.popleft()
            if len(recent) >= 30:
                raise HTTPException(429)
            recent.append(now)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            info = db.execute("SELECT verifier FROM review_access WHERE login=? AND expires>?",
                              (LOGIN, now)).fetchone()
            value = hashlib.sha256(body.access.encode()).hexdigest()
            if not secrets.compare_digest(value, info[0] if info else "0"*64) or not info or body.login != LOGIN:
                raise HTTPException(401, "Check your review credentials or request a renewal.")
            if not db.execute("""UPDATE store_challenges SET reviewer=? WHERE reviewer IS NULL AND
                secret IN (SELECT secret FROM challenges WHERE code=? AND home IS NULL AND expires>?)""",
                (LOGIN,body.code,now)).rowcount:
                raise HTTPException(409, "Use a new code from the Fire TV test app.")
        return {"ok":True}


def exchange(db, key, digest):
    """Called inside the same transaction as the one-use challenge check."""
    row = db.execute("""SELECT a.expires FROM store_challenges AS c
        JOIN review_access AS a ON a.login=c.reviewer WHERE c.secret=?""", (key,)).fetchone()
    if not row:
        return None
    now = int(time.time())
    if row[0] <= now:
        raise HTTPException(410)
    db.execute("DELETE FROM review_devices WHERE expires<=?", (now,))
    if db.execute("SELECT COUNT(*) FROM review_devices").fetchone()[0] >= 50:
        raise HTTPException(429)
    token = "lat_" + secrets.token_urlsafe(33)
    db.execute("INSERT INTO review_devices VALUES(?,?,?)", (digest(token),LOGIN,min(row[0],now+86400)))
    db.execute("DELETE FROM challenges WHERE secret=?", (key,))
    return dict(pending=False, token=token)


def device(request, registry, digest):
    auth = request.headers.get("authorization","")
    if not auth.startswith("Bearer lat_"):
        return False
    now = int(time.time())
    with registry() as db:
        return bool(db.execute("""SELECT 1 FROM review_devices AS d JOIN review_access AS a
            ON a.login=d.login WHERE d.digest=? AND d.expires>? AND a.expires>?""",
            (digest(auth[7:]),now,now)).fetchone())


def listing():
    return dict(photos=[dict(id=key,sender="Framelee demo",caption=caption)
                        for key,(_,caption) in SAMPLES.items()])


def sample(photo):
    if photo not in SAMPLES:
        raise HTTPException(404)
    name, _ = SAMPLES[photo]
    return FileResponse(Path(__file__).with_name("brand") / (name+".jpg"),media_type="image/jpeg")


def main():
    parser = argparse.ArgumentParser(description="Manage the sample-only Amazon review login")
    parser.add_argument("action", choices=("status","provision","revoke"))
    parser.add_argument("--verifier")
    parser.add_argument("--days", type=int, default=90)
    args = parser.parse_args()
    path = Path(os.getenv("FRAME_DIR","/data")).resolve() / "households-v2" / "pilot.sqlite"
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if args.action == "provision":
            provision(db, args.verifier or "", args.days)
        if args.action == "revoke":
            revoke(db)
        row = db.execute("SELECT expires FROM review_access WHERE login=?", (LOGIN,)).fetchone()
        if row:
            print(LOGIN, "expires", datetime.datetime.fromtimestamp(row[0], datetime.timezone.utc).isoformat())
        else:
            print("Review login disabled.")


if __name__ == "__main__":
    main()
